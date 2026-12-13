"""Der Aufseher: wählt Aufgaben, startet je Aufgabe eine Sitzung, prüft selbst, sichert, zählt, eskaliert.

Kein Modell entscheidet hier etwas. Umgesetzte Grundsätze (README): 2 (prüfen und sichern nach JEDER Sitzung, auch
nach Abbruch), 4 (eine Aufgabe pro Sitzung), 6 (Versuche mit Ursache), 7 (Stufen mit Kostendeckel).
"""
from __future__ import annotations

import datetime as dt
import threading
from collections import Counter
from collections.abc import Callable

from . import attempts as att
from .interfaces import ABBRUCH, Adapter, Harness
from .journal import Journal
from .model import Attempt, Cause, Status, Task, Tier, Verdict


def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


class Supervisor:
    def __init__(self, adapter: Adapter, harnesses: dict[str, Harness], tiers: list[Tier], journal: Journal,
                 clock: Callable[[], dt.datetime] = _now, log: Callable[[str], None] = print,
                 arbeiter: list[tuple[Adapter, dict[str, Harness]]] | None = None):
        """`arbeiter`: je paralleler Sitzung ein Adapter mit eigenem Arbeitsordner und seine Harnesses."""
        self.adapter, self.harnesses, self.tiers, self.journal = adapter, harnesses, tiers, journal
        self.clock, self.log = clock, log
        self.arbeiter = arbeiter or [(adapter, harnesses)]
        self.reihum = False                                   # True: erst jede Aufgabe einmal, dann Wiederholungen
        self.by_name = {t.name: t for t in tiers}

    # ---- Auswahl
    def tier_of(self, task: Task, history: list[Attempt]) -> Tier:
        """Niedrigste Stufe ab der aktuellen, in der die Aufgabe noch zählende Versuche frei hat."""
        start = [t.name for t in self.tiers].index(task.tier) if task.tier else 0
        for tier in self.tiers[start:]:
            if tier.human or att.counted(history, task.id, tier.name) < tier.max_attempts:
                return tier
        return self.tiers[-1]

    def affordable(self, tier: Tier) -> bool:
        if tier.daily_cost_cap <= 0:
            return True
        day = self.clock().date().isoformat()
        return self.journal.cost_on(tier.name, day) + tier.cost_budget <= tier.daily_cost_cap

    def available(self, tier: Tier, history: list[Attempt]) -> str:
        """Leer, wenn die Stufe jetzt arbeiten darf; sonst der Grund (Fenster, 24-h-Grenze, Pause, Tagesdeckel)."""
        now = self.clock()
        if tier.fenster and not in_window(tier.fenster, now):
            return f"außerhalb des Fensters {tier.fenster}"
        mine = [a for a in history if a.tier == tier.name]
        if tier.max_per_24h:
            seit = now - dt.timedelta(hours=24)
            if sum(1 for a in mine if dt.datetime.fromisoformat(a.started) >= seit) >= tier.max_per_24h:
                return f"{tier.max_per_24h} Versuche in 24 h erreicht"
        for a in mine:                                    # Pause aus dem Protokoll (überlebt einen Neustart)
            ra = int(a.extra.get("retry_after_s", 0) or 0)
            if ra and dt.datetime.fromisoformat(a.started) + dt.timedelta(seconds=a.seconds + ra) > now:
                return "pausiert (Abo-Limit o. ä.)"
        if not self.affordable(tier):
            return "Tagesdeckel erreicht"
        return ""

    def next_task(self, tasks: list[Task], history: list[Attempt], busy: dict[str, str] | None = None,
                  ) -> tuple[Task, Tier] | None:
        """Kleinste offene Aufgabe zuerst (günstige Treffer früh), Stufe nach Versuchsstand."""
        order = {t.name: i for i, t in enumerate(self.tiers)}
        skipped: set[str] = set()
        busy = busy or {}
        tries = Counter(a.task for a in history) if self.reihum else Counter()
        offen = {t.id for t in tasks if t.status is not Status.MATCHED}
        for task in sorted((t for t in tasks if t.status is Status.OPEN and t.id not in busy and not offen & set(t.nach)),
                           key=lambda t: (order.get(t.tier, 0), tries[t.id], t.size, t.id)):
            tier = self.tier_of(task, history)
            if tier.human:
                task.status, task.tier = Status.WAITING_HUMAN, tier.name
                self.log(f"{task.id} {task.name}: wartet auf den Menschen")
                continue
            if tier.name in busy.values() and (tier.cost_budget or tier.max_per_24h):
                continue                                  # begrenzte Stufe: nur einzeln, sonst reißt der Deckel
            why = self.available(tier, history)
            if why:
                if tier.name not in skipped:
                    self.log(f"Stufe {tier.name}: {why}; ihre Aufgaben warten")
                    skipped.add(tier.name)
                continue
            task.tier = tier.name
            return task, tier
        return None

    # ---- ein Versuch
    def attempt(self, task: Task, tier: Tier, history: list[Attempt], adapter: Adapter | None = None,
                harnesses: dict[str, Harness] | None = None) -> Attempt:
        adapter, harnesses = adapter or self.adapter, harnesses or self.harnesses
        started = self.clock()
        aid = f"{started.strftime('%Y%m%d-%H%M%S')}-{task.id.replace(':', '_')}-{tier.name}"
        prior = [a for a in history if a.task == task.id]
        notes_history = [a.notes for a in prior if a.notes]
        prompt = adapter.packet(task, notes_history)
        session = harnesses[tier.name].run(task, prompt, tier)
        check = adapter.verify(task)                     # IMMER prüfen, auch nach Budget-Abbruch
        cause = att.classify(session.ending, check.verdict)
        same_tier = [a for a in prior if a.tier == tier.name]
        counts = att.counts(cause, tier, same_tier)
        secured = ""
        if check.verdict is Verdict.MATCH:
            try:
                secured = adapter.secure(task, aid)
                task.status = Status.MATCHED
            except Exception as e:  # noqa: BLE001  Sichern gescheitert: Werkzeugproblem, nicht das Modell
                check.verdict, check.detail = Verdict.ERROR, f"Sichern fehlgeschlagen: {e}"
                cause, counts = Cause.INFRA, False
                adapter.archive(task, aid)
        else:
            adapter.archive(task, aid)
        a = Attempt(id=aid, task=task.id, tier=tier.name, started=started.isoformat(timespec="seconds"),
                    seconds=session.seconds, ending=session.ending, verdict=check.verdict, cause=cause,
                    counts=counts, cost=session.cost, tokens_in=session.tokens_in, tokens_out=session.tokens_out,
                    secured=secured, notes=check.detail[-2000:] if check.verdict is not Verdict.MATCH else "",
                    extra={"log": session.log, "retry_after_s": session.retry_after_s,
                           "waited_s": round(session.waited_s), **check.extra})
        self.journal.append(a)
        self.log(f"{aid}: {session.ending.value} → {check.verdict.value} ({cause.value}"
                 f"{', zählt' if counts else ''}){' gesichert ' + secured if secured else ''}")
        return a

    # ---- Schleife
    def run(self, max_attempts: int | None = None, should_stop: Callable[[], bool] = lambda: False,
            nur: list[str] | None = None) -> int:
        """Alle Arbeiter nehmen sich Aufgaben aus derselben Liste; eine Aufgabe ist immer nur bei einem in Arbeit.
        `nur`: auf diese Aufgaben beschränken (gezielter Test), jede erst einmal, dann die Wiederholungen."""
        tasks = self.adapter.tasks()
        if nur:
            fehlt = set(nur) - {t.id for t in tasks}
            if fehlt:
                raise SystemExit(f"keine Aufgaben dieses Projekts (oder über max_bytes): {', '.join(sorted(fehlt))}")
            tasks, self.reihum = [t for t in tasks if t.id in nur], True
        matched_before = {a.task for a in self.journal.load() if a.verdict is Verdict.MATCH}
        for t in tasks:                                       # Stand aus dem Protokoll wiederherstellen
            if t.id in matched_before:
                t.status = Status.MATCHED
        ABBRUCH.clear()
        cv = threading.Condition()
        busy: dict[str, str] = {}                             # Aufgabe -> Stufe
        fehler: list[BaseException] = []
        done = 0

        def arbeite(adapter: Adapter, harnesses: dict[str, Harness]) -> None:
            nonlocal done
            while True:
                with cv:
                    while True:
                        if fehler or ABBRUCH.is_set() or should_stop() or (max_attempts is not None and done >= max_attempts):
                            return
                        history = self.journal.load()
                        picked = self.next_task(tasks, history, busy)
                        if picked:
                            break
                        if not busy:
                            self.log("keine Aufgabe mehr für eine Agentenstufe")
                            return
                        cv.wait()                             # ein laufender Versuch kann seine Aufgabe wieder freigeben
                    task, tier = picked
                    busy[task.id] = tier.name
                    done += 1
                try:
                    self.attempt(task, tier, history, adapter, harnesses)
                except BaseException as e:  # noqa: BLE001  die anderen beenden ihren Versuch, dann weiterreichen
                    fehler.append(e)
                finally:
                    with cv:
                        del busy[task.id]
                        cv.notify_all()

        if len(self.arbeiter) == 1:
            arbeite(*self.arbeiter[0])
        else:
            threads = [threading.Thread(target=arbeite, args=a, name=f"arbeiter-{i}") for i, a in enumerate(self.arbeiter, 1)]
            for t in threads:
                t.start()
            while any(t.is_alive() for t in threads):
                try:
                    for t in threads:
                        t.join()
                except KeyboardInterrupt:
                    self.log("Abbruch: laufende Sitzungen werden beendet")
                    ABBRUCH.set()
        if fehler:
            raise fehler[0]
        return done


def in_window(fenster: str, now: dt.datetime) -> bool:
    """"HH:MM-HH:MM" in Ortszeit; Ende < Anfang heißt über Mitternacht."""
    a, b = (dt.time.fromisoformat(x.strip()) for x in fenster.split("-"))
    t = now.time()
    return a <= t < b if a <= b else (t >= a or t < b)


def summary(tasks: list[Task], history: list[Attempt]) -> dict:
    matched = [t for t in tasks if t.status is Status.MATCHED]
    return {
        "tasks": len(tasks), "matched": len(matched),
        "bytes_total": sum(t.size for t in tasks), "bytes_matched": sum(t.size for t in matched),
        "attempts": len(history), "counted": sum(a.counts for a in history),
        "by_cause": {c.value: sum(a.cause is c for a in history) for c in Cause},
        "cost": round(sum(a.cost for a in history), 4),
        "hours": round(sum(a.seconds for a in history) / 3600, 2),
    }
