"""Harness `opencode`: eine Sitzung `opencode run` je Aufgabe, mit Zeit- (und optional Kosten-)Budget der Stufe."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from ..core.interfaces import ABBRUCH, Session
from ..core.model import Ending, Task, Tier

# Der Anbieter verweigert die Sitzung: kein Versuch des Modells (opencode beendet sich dann trotzdem mit 0).
# Übernommen aus poolrad-decomp, tools/agent/worker.py (MIT, siehe LICENSE), um drei Muster erweitert.
PROVIDER_ERROR = re.compile(r"exceed your available credits|insufficient credits|insufficient_quota|"
                            r"credit balance is too low|payment required|Model unavailable|ECONNREFUSED|"
                            r"fetch failed", re.I)

# Das Modell beendet seine Antwort manchmal mitten im Denken, ohne Text und ohne Werkzeugaufruf (07.12.: 8 Sitzungen). Dann weiter in derselben Sitzung.
WEITER = ("Your last answer stopped in the middle of your reasoning, before you wrote or ran anything. Do not start the analysis again. "
          "Write the complete draft file NOW, with guesses where you are unsure, run the check and fix the first difference it shows.")

# Manche Sitzungen denken und lesen stundenlang, ohne je einen Entwurf zu schreiben (F093DC, 08.12.: drei Versuche, 230 min). Dann anhalten und anstoßen.
SCHREIB = ("Stop analysing. You have worked for a long time and the file you have to deliver is still missing or unchanged. Your next action must be to WRITE it (or, if a draft was given, to EDIT that draft: start with the first compiler error), "
           "with your best guess for every open question, and then to run the check. The checker shows the first difference within a second: it decides, not your reasoning. "
           "Do not read more tools, listings or other solutions before the first check.")


@dataclass
class OpenCode:
    model: str                          # z. B. "llamacpp/qwen4-35b-a3b"
    workdir: Path                       # Checkout, in dem der Agent arbeitet
    log_dir: Path
    command: str = "opencode"
    cost_poll_s: int = 30
    nachhaken: int = 2                  # so oft weiterschicken, wenn die Sitzung mitten im Denken endet
    entwurf: Callable[[Task], bool] | None = None              # gibt es schon einen Entwurf?
    lebenszeichen: Callable[[Task, str], bool] | None = None   # (Aufgabe, Log bisher) -> arbeitet die Sitzung am Ergebnis?

    def run(self, task: Task, prompt: str, tier: Tier) -> Session:
        """Eine Sitzung, danach ist sie auch im opencode-Dienst beendet (er rechnet sonst weiter, wenn nur der Aufrufer weg ist)."""
        beende_aktive(self.command, lambda i: self._hier(i))       # Reste eines angehaltenen Laufs im selben Arbeitsordner
        sid = "ses_arch" + uuid.uuid4().hex[:20]
        try:
            return self._sitzung(task, prompt, tier, sid)
        finally:
            beende_aktive(self.command, lambda i: i == sid)

    def _hier(self, sid: str) -> bool:
        """Sitzung des Aufsehers (Kennung ses_arch…) in unserem Arbeitsordner?"""
        if not sid.startswith("ses_arch"):
            return False
        d = _api(self.command, "get", f"/api/session/{sid}").get("data") or {}
        ordner = (d.get("location") or {}).get("directory") or d.get("directory") or ""
        return bool(ordner) and Path(ordner).resolve() == Path(self.workdir).resolve()

    def _sitzung(self, task: Task, prompt: str, tier: Tier, sid: str) -> Session:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        log = self.log_dir / f"{stamp}-{task.id.replace(':', '_')}-{tier.name}.log"
        (log.with_suffix(".prompt.md")).write_text(prompt, encoding="utf-8")
        cmd = [self.command, "run", "--auto", "--archived", "--session", sid, "--model", self.model,
               "--title", f"{tier.name} {task.id} {task.name}", prompt]
        lebt = (lambda text: self.lebenszeichen(task, text)) if self.lebenszeichen else None
        s = run_bounded(cmd, self.workdir, log, tier, lambda: session_cost(self.command, sid), self.cost_poll_s, lebt,
                        lambda: session_wait(self.command, sid), halt=self._halt(task, tier, 0.0, sid))
        stoss = 0                                             # Aufforderungen zum Schreiben, zählen nicht als Nachhaken
        haken = 0
        while haken < self.nachhaken:
            rest = tier.time_budget_s + s.waited_s - s.seconds if tier.time_budget_s else 0
            if s.ending is not Ending.DONE or (tier.time_budget_s and rest < 60):
                break
            if s.angehalten:
                stoss, text = stoss + 1, SCHREIB
            elif endete_im_denken(self.command, sid):
                haken, text = haken + 1, WEITER
            else:
                break
            schon = s.waited_s
            frueh = max(60, round(tier.fruehpruefung_s + schon - s.seconds)) if tier.fruehpruefung_s else 0
            n = run_bounded([self.command, "run", "--auto", "--session", sid, "--model", self.model, text], self.workdir, log,
                            replace(tier, time_budget_s=round(rest), fruehpruefung_s=frueh),
                            lambda: session_cost(self.command, sid), self.cost_poll_s, lebt,
                            lambda: max(0.0, session_wait(self.command, sid) - schon), anhaengen=True,
                            halt=self._halt(task, tier, s.seconds, sid) if stoss < 3 else None)
            s = replace(n, seconds=s.seconds + n.seconds, waited_s=schon + n.waited_s)
        return s

    def _halt(self, task: Task, tier: Tier, vorher: float, sid: str) -> Callable[[float], bool] | None:
        """Prüft jede Sekunde: Frist ohne Entwurf abgelaufen? Nach einer Aufforderung beginnt die Frist neu. Wartezeit zählt nicht mit."""
        if not tier.entwurf_s or not self.entwurf:
            return None
        basis = session_wait(self.command, sid) if vorher else 0.0
        frist = [float(tier.entwurf_s)]

        def halt(t: float) -> bool:
            if t < frist[0] or self.entwurf(task):
                return False
            neu = tier.entwurf_s + max(0.0, session_wait(self.command, sid) - basis)
            if neu > frist[0] + 1 and t < neu:
                frist[0] = neu
                return False
            return True
        return halt


def run_bounded(cmd: list[str], cwd: Path, log: Path, tier: Tier, cost_of=lambda: None,
                poll_s: int = 30, lebt: Callable[[str], bool] | None = None,
                wartete: Callable[[], float] = lambda: 0.0, anhaengen: bool = False,
                halt: Callable[[float], bool] | None = None) -> Session:
    """Startet `cmd` in eigener Prozessgruppe, beendet sie bei Zeit- oder Kostenbudget. Ende-Ursache wie im Kern.

    `wartete` liefert die Sekunden, die die Sitzung bisher auf das Modell gewartet hat (zwei Sitzungen passen nicht immer zusammen in den
    Kontextspeicher). Sie verlängern das Zeitbudget, höchstens auf das Doppelte. Gefragt wird nur, wenn eine Grenze erreicht ist."""
    t0 = naechste = time.monotonic()
    naechste += poll_s                                        # Kosten nur alle poll_s abfragen, Abbruch jede Sekunde
    ending = Ending.DONE
    frueh = tier.fruehpruefung_s if lebt else 0               # einmalige Prüfung, danach 0
    grund, angehalten = "", False
    ende, frueh_ab = tier.time_budget_s, frueh                # verschieben sich um die Wartezeit
    with log.open("a" if anhaengen else "w", encoding="utf-8") as f:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=True)
        try:
            while True:
                rest = ende - (time.monotonic() - t0) if tier.time_budget_s else None
                if rest is not None and rest <= 0:
                    neu = min(tier.time_budget_s + wartete(), 2 * tier.time_budget_s)
                    if neu > ende + 1:
                        ende = neu
                        continue
                    ending = Ending.BUDGET
                    break
                try:
                    p.wait(timeout=min(1, poll_s, rest) if rest is not None else min(1, poll_s))
                    break
                except subprocess.TimeoutExpired:
                    pass
                if halt and halt(time.monotonic() - t0):
                    angehalten, grund = True, ", angehalten: noch kein Entwurf"
                    break
                if frueh and time.monotonic() - t0 >= frueh_ab:
                    if (neu := frueh + wartete()) > frueh_ab + 1:
                        frueh_ab = neu
                        continue
                    if not lebt(log.read_text(encoding="utf-8", errors="replace")):
                        ending, grund = Ending.BUDGET, f", kein Lebenszeichen nach {frueh} s"
                        break
                    frueh = 0
                if ABBRUCH.is_set():
                    ending = Ending.OPERATOR
                    break
                if tier.cost_budget and time.monotonic() >= naechste:
                    naechste = time.monotonic() + poll_s
                    c = cost_of()
                    if c is not None and c >= tier.cost_budget:
                        ending = Ending.BUDGET
                        break
        except KeyboardInterrupt:
            ending = Ending.OPERATOR
        finally:
            if p.poll() is None:
                _kill_group(p)
    secs = time.monotonic() - t0
    text = log.read_text(encoding="utf-8", errors="replace")
    if ending is Ending.DONE and PROVIDER_ERROR.search(text[-20000:]):
        ending = Ending.INFRA
    with log.open("a", encoding="utf-8") as f:
        f.write(f"\n# Sitzungsende: {ending.value}, Exit {p.returncode}, {secs:.0f} s{grund}\n")
    cost = cost_of() or 0.0
    return Session(ending=ending, seconds=secs, cost=cost, log=str(log), waited_s=wartete(), angehalten=angehalten)


def _kill_group(p: subprocess.Popen) -> None:
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(p.pid, sig)
        except ProcessLookupError:
            return
        try:
            p.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _api(command: str, methode: str, pfad: str) -> dict:
    try:
        r = subprocess.run([command, "api", methode, pfad], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        d = json.loads(r.stdout or "{}")
        return d if isinstance(d, dict) else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def beende_aktive(command: str, welche: Callable[[str], bool], warte_s: float = 15.0) -> list[str]:
    """Unterbricht laufende Sitzungen im opencode-Dienst, für die `welche` zutrifft, und wartet kurz, bis sie stehen."""
    def aktiv() -> list[str]:
        d = _api(command, "get", "/api/session/active").get("data") or {}
        ids = list(d) if isinstance(d, dict) else [x if isinstance(x, str) else x.get("id", "") for x in d]
        return [i for i in ids if i and welche(i)]
    ziel = aktiv()
    for i in ziel:
        _api(command, "post", f"/api/session/{i}/interrupt")
    ende = time.monotonic() + warte_s
    while ziel and time.monotonic() < ende and aktiv():
        time.sleep(1)
    return ziel


def endete_im_denken(command: str, sid: str) -> bool:
    """Besteht die letzte Antwort der Sitzung nur aus Denken (kein Text, kein Werkzeugaufruf)?"""
    try:
        r = subprocess.run([command, "api", "get", f"/api/session/{sid}/message"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)                # die erste Seite enthält die neuesten Nachrichten
        m = [x for x in json.loads(r.stdout)["data"] if x.get("type") == "assistant"]
        teile = max(m, key=lambda x: x["time"]["created"]).get("content") or []
        return bool(teile) and all(t.get("type") == "reasoning" for t in teile)
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return False


def session_wait(command: str, sid: str, ab_s: float = 15.0) -> float:
    """Sekunden, die die Sitzung auf das erste Token gewartet hat (nur Schritte über `ab_s`; normal ist unter 1 s)."""
    warten, gesehen, cursor = 0.0, set(), ""
    try:
        while True:                                           # je Abfrage kommen nur 50 Nachrichten
            r = subprocess.run([command, "api", "get", f"/api/session/{sid}/message{'?cursor=' + cursor if cursor else ''}"],
                               capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            d = json.loads(r.stdout)
            neu = [m for m in d["data"] if m["id"] not in gesehen]
            for m in neu:
                gesehen.add(m["id"])
                t = m.get("time") or {}
                if m.get("type") == "assistant" and t.get("created"):
                    bis = t.get("firstToken") or t.get("completed") or time.time() * 1000
                    s = (bis - t["created"]) / 1000
                    warten += s if s > ab_s else 0.0
            cursor = (d.get("cursor") or {}).get("next") or ""
            if not neu or not cursor:
                return warten
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return warten


# Übernommen aus poolrad-decomp, tools/agent/worker.py (MIT, siehe LICENSE); Befehlsname als Parameter.
def session_cost(command: str, sid: str) -> float | None:
    """Was opencode für die Sitzung meldet (bei lokalen Modellen 0), oder None."""
    try:
        r = subprocess.run([command, "api", "get", f"/api/session/{sid}"], capture_output=True, text=True,
                           timeout=20, stdin=subprocess.DEVNULL)
        return float(json.loads(r.stdout)["data"]["cost"]) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return None
