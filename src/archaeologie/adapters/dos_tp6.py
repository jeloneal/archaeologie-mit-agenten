"""Adapter `dos_tp6`: byte-genaue Rekonstruktion eines DOS-Programms in Turbo Pascal 6.0.

Arbeitet in einem Checkout eines Projekts mit der Werkzeugkette des Pool-of-Radiance-Projekts (`make packet`,
`make match`, `re/symbols.toml`). Das Lock-, Übergabe- und Worker-System des Projekts wird NICHT benutzt: Auswahl,
Zählung und Sicherung macht der Aufseher dieses Repos (docs/ERKENNTNISSE.md: Übergaben sperrten Einheiten).
"""
from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..core.interfaces import Check
from ..core.model import Status, Task, Verdict

# Pfade, die ein Agent ändern darf und die beim Sichern bzw. Zurücksetzen berücksichtigt werden
SICHERN = ("src", "re", "tools/re/tp_idioms")

RULES = """You are decompiling ONE routine of a DOS program into Turbo Pascal 6.0 source that the original compiler
turns into the original bytes. `make match` is the proof. A supervisor script runs you, checks the result itself
after you stop (also if you run out of time) and commits a match. You do not commit.

Routine: {id} {name} (unit {unit}, about {size} bytes). Source file: src/{unit_upper}.PAS.
Working directory: {repo}

Do:
1. Read the work packet below (frame, calls, globals, literal pool, callers, prior learnings).
2. Replace the routine's `{{@stub}}` line in src/{unit_upper}.PAS with Pascal of the same control flow and
   evaluation order. A callee that is still a stub gets the signature its callers' pushes show.
3. Run `make match UNIT={unit} FN={name}` until it prints MATCH for this routine. Settle compiler questions
   with `make tpc SRC=<probe>.pas DISASM=1` probes (put probes under tools/re/tp_idioms/{unit}/), and search
   `make learn UNIT={unit} QUERY="<symptom>"` before a new probe.
4. As soon as it matches: STOP. Naming, comments and readability are a separate later task.

Never: commit, merge, reset, stash; edit tools/ (except new probes), tests/, Makefile, poolrad/; use inline
machine code; run make claim/handoff/heartbeat/unlock/check/worker.
If you cannot match it, leave your best draft in the source and stop: the supervisor saves it for the next try.
"""


@dataclass
class DosTp6:
    repo: Path                         # Checkout mit Makefile, re/symbols.toml, src/
    units: list[str]
    run_dir: Path                      # Ablage für Entwürfe und Prüferausgaben je Versuch
    make_timeout_s: int = 600
    author: str = ""                   # optional: Commit-Autor "Name <mail>"; leer = Git-Konfiguration
    _names: dict = field(default_factory=dict)

    # ---- Aufgaben
    def tasks(self) -> list[Task]:
        data = tomllib.loads((self.repo / "re/symbols.toml").read_text(encoding="utf-8"))
        out = []
        for r in data.get("routine", []):
            if r.get("unit") not in self.units or r.get("external"):
                continue
            if r.get("name", "").endswith("_init") and int(r.get("size", 0)) <= 8:
                continue                                    # leere Initialisierungsteile
            t = Task(id=r["id"], unit=r["unit"], name=r["name"], size=int(r.get("size", 0)))
            if r.get("level") not in (None, "", "none"):
                t.status = Status.MATCHED
            self._names[t.id] = t.name
            out.append(t)
        return out

    # ---- Auftrag
    def packet(self, task: Task, history: list[str]) -> str:
        r = self._make("packet", f"FN={task.name}")
        m = re.search(r"packet: wrote (\S+)", r.stdout)
        body = (self.repo / m.group(1)).read_text(encoding="utf-8") if m else f"(no packet: {r.stdout[-500:]})"
        head = RULES.format(id=task.id, name=task.name, unit=task.unit, unit_upper=task.unit.upper(),
                            size=task.size, repo=self.repo)
        hist = ""
        if history:
            hist = "\n## Earlier attempts on this routine (verifier output, newest last)\n\n" + "\n\n---\n\n".join(
                h[-1500:] for h in history[-3:])
        return f"{head}{hist}\n\n# Work packet\n\n{body}"

    # ---- Prüfer
    def verify(self, task: Task) -> Check:
        r = self._make("match", f"UNIT={task.unit}")
        return parse_match(r.stdout + r.stderr, task.name, r.returncode)

    # ---- Sichern / Zurücksetzen
    def secure(self, task: Task, attempt_id: str) -> str:
        w = self._make("match", f"UNIT={task.unit}", "WRITE=1")
        if parse_match(w.stdout + w.stderr, task.name, w.returncode).verdict is not Verdict.MATCH:
            raise RuntimeError(f"{task.id}: Treffer ließ sich mit WRITE=1 nicht bestätigen")
        self._git("add", "-A", "--", *SICHERN)
        msg = f"{task.unit}: decompile {task.name} ({task.id}) [L2]\n\nVersuch: {attempt_id}"
        args = ["commit", "-q", "-m", msg] + ([f"--author={self.author}"] if self.author else [])
        self._git(*args)
        return self._git("rev-parse", "--short", "HEAD").stdout.strip()

    def archive(self, task: Task, attempt_id: str) -> str:
        d = self.run_dir / attempt_id
        d.mkdir(parents=True, exist_ok=True)
        diff = self._git("diff", "HEAD", "--", *SICHERN).stdout
        neu = self._git("ls-files", "--others", "--exclude-standard", "--", *SICHERN).stdout.split()
        (d / "entwurf.diff").write_text(diff, encoding="utf-8")
        for rel in neu:
            ziel = d / "neu" / rel
            ziel.parent.mkdir(parents=True, exist_ok=True)
            ziel.write_bytes((self.repo / rel).read_bytes())
        self._git("checkout", "--", *SICHERN)
        if neu:
            self._git("clean", "-fdq", "--", *SICHERN)
        return str(d)

    # ---- Hilfen
    def _make(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["make", *args], cwd=self.repo, capture_output=True, text=True,
                              timeout=self.make_timeout_s, stdin=subprocess.DEVNULL)

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, check=True)


def parse_match(out: str, name: str, returncode: int) -> Check:
    """Urteil aus der Ausgabe von `make match UNIT=<u>`.

    MATCH  nur, wenn die Routine MATCH ist UND in der Einheit nichts außer Stubs abweicht (sonst hätte der Agent
           eine andere, schon gematchte Routine beschädigt).
    DIFFER Routine weicht ab, ist noch Stub, oder die Einheit übersetzt nicht (Fehler im Pascal des Agenten).
    ERROR  Werkzeug selbst kaputt (Python-Traceback) oder keine verwertbare Ausgabe ohne Übersetzungsfehler.
    """
    tail = out[-3000:]
    if "Traceback (most recent call last)" in out:
        return Check(Verdict.ERROR, detail=tail)
    summ = re.search(r"^match \S+: (\d+) matched, (\d+) nested, (\d+) differ, (\d+) stubs", out, re.M)
    routine = re.search(rf"^(MATCH|DIFF|stub)\s+{re.escape(name)}\s", out, re.M)
    if summ is None:
        compile_error = re.search(r"Error \d+|error", out)
        return Check(Verdict.DIFFER if compile_error else Verdict.ERROR, detail=tail)
    differ = int(summ.group(3))
    if routine and routine.group(1) == "MATCH" and differ == 0:
        return Check(Verdict.MATCH, detail=routine.group(0))
    lines = [ln for ln in out.splitlines() if ln.startswith(("DIFF", "MATCH", "stub"))]
    return Check(Verdict.DIFFER, detail="\n".join(lines[-40:]) + "\n" + summ.group(0))
