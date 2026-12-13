"""Kommandozeile: `stand` wertet ein Versuchsprotokoll aus, `lauf` startet den Aufseher für ein Projekt."""
from __future__ import annotations

import argparse
import signal
import json
from collections import Counter
from pathlib import Path

from .core.journal import Journal
from .core.supervisor import summary


def cmd_stand(journal: Path) -> None:
    h = Journal(journal).load()
    out = {
        "versuche": len(h),
        "treffer": sum(x.verdict.value == "match" for x in h),
        "zaehlend": sum(x.counts for x in h),
        "ursachen": dict(Counter(x.cause.value for x in h)),
        "stufen": dict(Counter(x.tier for x in h)),
        "stunden": round(sum(x.seconds for x in h) / 3600, 2),
        "kosten": round(sum(x.cost for x in h), 4),
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_lauf(projekt_toml: Path, anzahl: int | None, trocken: bool, parallel: int = 1,
             nur: list[str] | None = None, worktree: bool = False, minuten: int = 0) -> None:
    from . import projekt
    from .core.interfaces import ABBRUCH
    cfg = projekt.load(projekt_toml)
    if nur:
        cfg["projekt"]["max_bytes"] = 0                       # ausdrücklich genannte Aufgaben gelten auch über der Größengrenze
    for s in cfg["stufe"] if minuten else []:
        if not s.get("human"):
            if s.get("fruehpruefung_s"):
                s["fruehpruefung_s"] = round(s["fruehpruefung_s"] * minuten * 60 / s["time_budget_s"])
            s["time_budget_s"] = minuten * 60
    sup = projekt.supervisor(cfg, 1 if trocken else parallel, worktree and not trocken)
    if trocken:
        tasks = sup.adapter.tasks()
        history = sup.journal.load()
        print(json.dumps(summary(tasks, history), ensure_ascii=False, indent=1))
        picked = sup.next_task(tasks, history)
        if picked is None:
            print("keine Aufgabe für eine Agentenstufe")
            return
        task, tier = picked
        prompt = sup.adapter.packet(task, [a.notes for a in history if a.task == task.id and a.notes])
        print(f"nächste Aufgabe: {task.id} {task.name} ({task.size} B), Stufe {tier.name}, "
              f"Budget {tier.time_budget_s // 60} min, Auftrag {len(prompt)} Zeichen")
        print(prompt[:1500])
        return
    # „systemctl stop“ schickt SIGTERM: Sitzungen beenden (auch im opencode-Dienst), Stand ablegen, keinen neuen Versuch beginnen
    angehalten = []

    def anhalten(*_):
        angehalten.append(1)
        ABBRUCH.set()
    signal.signal(signal.SIGTERM, anhalten)
    n = sup.run(max_attempts=anzahl, nur=nur)
    if angehalten:
        print("angehalten")
        raise SystemExit(143)                                 # kein normales Ende: lauf_danach.sh startet dann nichts
    print(f"{n} Versuche")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="archaeologie", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stand", help="Versuchsprotokoll auswerten")
    st.add_argument("journal", type=Path, help="Pfad zu versuche.jsonl")
    la = sub.add_parser("lauf", help="Aufseher für ein Projekt starten")
    la.add_argument("projekt", type=Path, help="Pfad zu projekt.toml")
    la.add_argument("--anzahl", type=int, default=None, help="höchstens so viele Versuche")
    la.add_argument("--parallel", type=int, default=1, help="so viele Sitzungen gleichzeitig, je mit eigenem Worktree")
    la.add_argument("--aufgaben", default="", help="nur diese Aufgaben, durch Komma getrennt (gezielter Test)")
    la.add_argument("--worktree", action="store_true", help="auch eine einzelne Sitzung in einem eigenen Worktree arbeiten lassen")
    la.add_argument("--minuten", type=int, default=0, help="Zeitbudget je Versuch statt des Werts aus projekt.toml")
    la.add_argument("--trocken", action="store_true", help="nur nächste Aufgabe und Auftrag zeigen, kein Agent")
    a = ap.parse_args(argv)
    if a.cmd == "stand":
        cmd_stand(a.journal)
    elif a.cmd == "lauf":
        cmd_lauf(a.projekt, a.anzahl, a.trocken, a.parallel, [x for x in a.aufgaben.split(",") if x] or None, a.worktree, a.minuten)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
