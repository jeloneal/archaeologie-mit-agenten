"""Adapter `st_modula2`: byte-genaue Rekonstruktion eines Atari-ST-Programms in Modula-2/ST (TDI 3.00a).

Arbeitet im Projektordner mit `make packet/match/tpc`; Makefile, Compiler und Werkzeuge bringt das Projekt mit
(nicht Teil dieses Repos). Jede Aufgabe ist eine eigene Datei
src/<Aufgabe>.MOD, die allein übersetzt wird: ein Agent kann keine andere, schon gelöste Prozedur beschädigen.
Aufgaben sind äußere Prozeduren; innere (verschachtelte) gehören zur Aufgabe der äußeren.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from ..core.interfaces import Check
from ..core.model import Status, Task, Verdict

SICHERN = ("src", "proben", "module")
FREMD = ("vorlagen", "compiler", "disasm")
AUFTRAG = "AUFTRAG.md"                 # Kopie des Auftrags im Arbeitsordner: überlebt eine Zusammenfassung der Sitzung

RULES = """You are decompiling ONE procedure of an Atari ST game into Modula-2 source that the original compiler
(TDI Modula-2/ST 3.00a, default options) turns into the original bytes. `make match` is the proof. A supervisor
script runs you, checks the result itself after you stop and commits a match. You do not commit.

Procedure: {name}, {size} bytes (including nested procedures). Source file to write: src/{name}.MOD
Working directory: {repo}
This whole task, with the original code, is also in the file AUFTRAG.md. If your context was summarized or you miss the
code listing, read AUFTRAG.md again instead of searching disasm/.

Work by testing, not by reasoning. The compiler answers in one second what takes thousands of words to derive.
Your FIRST action is to write a complete draft, even if parts are guesses, and to run `make match` on it. Do not
simulate the compiler, the stack or the CPU in your head: if you are unsure, guess, run, read the first difference.
The packet has all you need to start. Do not study werkzeuge/ or the Makefile first.

Do:
1. Skim the work packet below: original code, called procedures, globals, callers, compiler idioms.
2. Write src/{name}.MOD as a complete module:
     MODULE {name};
     FROM GEMDOS IMPORT ConOut;              (* only what is called *)
     VAR g2443A: INTEGER;                    (* globals, named after their address *)
     PROCEDURE F01BD4(s: ARRAY OF CHAR); BEGIN END F01BD4;     (* empty stub for every other called Fxxxxx *)
     PROCEDURE F027CA(x: CARDINAL): CARDINAL; END F027CA;      (* stub of a function: no BEGIN, no RETURN *)
     PROCEDURE {name}; ... END {name};
     BEGIN END {name}.
3. Run `make match FN={name}` until the last line is `ergebnis {name}: MATCH`. A run takes about one second, so
   run it early and often and fix the FIRST difference it shows. Offsets in its output are those of the packet.
4. If you are unsure which source form gives which code, write a small module proben/P1.MOD and run
   `make tpc SRC=proben/P1.MOD`: it prints the compiler's code. File names have at most 8 characters.
5. As soon as it matches: STOP. Good names and comments are a separate later task.

Facts:
- Parameters are pushed left to right: the LAST one is at 8(A6). CHAR/BOOLEAN take 2 bytes on the stack.
  `ARRAY OF CHAR` = address plus HIGH (2 bytes, above the address). A value ARRAY OF parameter is copied at entry
  (chk #$7fff ... dbra): that code comes from the declaration, do not write it yourself.
- FUNCTION or not: if the code goes on after `rts` with `moveq #1,d0 / jsr GEMX.HALTX`, the procedure is a function
  with a result type; without that tail it is a plain procedure. The compiler adds the tail, the prologue
  (moveq/jsr STACKTEST/link) and `unlk/rts` itself: never write or import HALTX or STACKTEST.
- Function result: it is stored directly above the parameters. One word parameter at 8(A6): result at $a(A6); two:
  $c(A6). The caller makes room first (`subq.l #2,a7`, #4 for a 4-byte result), pushes the parameters, calls, removes
  the parameters (`addq.l`) and takes the result with `(a7)+`.
- 0(A6) is the saved A6 (4 bytes), 4(A6) the return address (4 bytes), parameters start at 8(A6).
- `cmp.w <ea>,Dn` tests Dn against <ea>: `cmp.w 8(a6),d5 / sls d5` is `d5 <= param`. Unsigned: sls shi scs scc
  (CARDINAL, CHAR). Signed: sle sgt slt sge (INTEGER). `Scc / neg.b` just makes a BOOLEAN.
- `movea.l 8(a6),a4 / lea -n(a6),a3 / move.l (a4)+,(a3)+ ...` at entry is the copy of a RECORD or array value
  parameter. It comes from the declaration.
- CASE: `jsr GEMX.CASEX` is followed by the smallest value, the number of values minus 1 and the offset of the jump table. Without ELSE the
  compiler puts a trap (`moveq #2,d0 / jsr GEMX.HALTX`, 8 bytes) right after the table. If there is no trap, the source has an ELSE; if
  the `jmp` before the table goes straight to the end, it is an empty one: `... ELSE END`.
- Types of library modules (e.g. DiskInfoBuffer of GEMDOS) are imported by name; see compiler/def/<MODULE>.DEC.
- Locals: the first declared is at the highest address (-2(A6) for a word), in declaration order downwards.
- Unsigned branches (bls, bcc, bhi, bcs) = CARDINAL/CHAR, signed ones (ble, bge, bgt, blt) = INTEGER.
- A loop that ends with `addq.w #1,v / cmpi.w #n+1,v / bne <top>` is `FOR v := a TO n DO`, also when v is a GLOBAL variable (gXXXXX). REPEAT and
  LOOP never give a `bne` straight back to the top: they give `beq` over a `bra`.
- Several conditional branches to the same label directly BELOW, followed by `bra`/`bra.w` back to the top of the loop, are `REPEAT ... UNTIL (a) OR (b) OR (c)`,
  not a LOOP with IF. Such loops can be nested: one `UNTIL` directly after the other.
- `chk #n` is the array bounds check: the index range has n+1 elements.
- Procedure names must be exactly the Fxxxxx names of the packet. Nested procedures are declared inside.
- Assigning arrays or records needs the same named TYPE on both sides. Keywords are upper case.

Never: commit, merge, reset, stash; edit werkzeuge/, re/, Makefile, vorlagen/, compiler/; use CODE or SETREG.
If you cannot match it, leave your best draft in src/{name}.MOD and stop: the supervisor keeps it for the next try.
"""

RUMPF = (("decompiling ONE procedure of", "decompiling ONE module body (the main code of a module) of"),
         ("Procedure: {name}, {size} bytes (including nested procedures).", "Module body: {name}, {size} bytes."),
         ("     PROCEDURE {name}; ... END {name};\n     BEGIN END {name}.\n", "     BEGIN ... the statements ... END {name}.                  (* there is no PROCEDURE {name} *)\n"))

MODUL = """You are putting ONE module of an Atari ST game back together in Modula-2. Every procedure of it is already solved: each one compiles to the
original bytes ON ITS OWN. Now they must compile TOGETHER as one module, again to the original bytes. `make modul M={name}` is the proof.
A supervisor script runs you, checks the result itself after you stop and commits a match. You do not commit.

Module: {name}, {size} bytes. Working directory: {repo}
Files to write: module/{name}.MOD and module/{name}.DEF. This task is also in the file AUFTRAG.md: read it again if your context was summarized.

What is there:
- module/{name}.MOD: raw draft made by a script (or your state from the last attempt). All procedures are in the right order, stubs are gone, imports are collected.
  Above each procedure a comment `(* Fxxxxx solved with: ... *)` shows the types and variables that its single solution used. It does not compile yet.
- module/{name}.DEF: shared types and variables, checked against the original addresses (`make layout M={name}`). Fields are named after their hex offset.
- src/<procedure>.MOD: the single solutions, known to be right. Look there when in doubt what the code must do.

Do:
1. Put the headers of the exported procedures (list below) into module/{name}.DEF and into its EXPORT QUALIFIED list, with the shared types in place of the private
   ones (a 32-byte picture is `Bild`, whatever it was called in the single solution).
2. Go through module/{name}.MOD from top to bottom. Replace private types and field names by the shared ones of {name}.DEF (field at offset $16 = f16), delete the
   comment when a procedure is done. Types that only {name} needs may be declared once at the top of the .MOD file.
   Work in small steps: a few procedures, then save the file with your edits and run the check. Do not plan the whole module first, and do not read all of src/ first.
3. Run `make modul M={name}` early and often. First it lists compiler errors, then for each procedure the first difference. Fix them one after the other.
4. As soon as it says `ergebnis {name}: MATCH`: STOP. Good names are a separate later task.

Facts:
- Procedures must stay in the given order and nesting, nothing may be added or left out. Some are nested inside others although they do not use their variables:
  the original order of the code demands it. Calls between procedures of the module now go to the real ones.
- Signed or unsigned: if a variable is INTEGER in one solution and CARDINAL in another, choose one type and convert in the other place. `INTEGER(x)` and `CARDINAL(x)`
  are type transfers and give no code; check each place with the compiler. You may change INTEGER/CARDINAL/CHAR/BOOLEAN of fields and variables in {name}.DEF, but not
  sizes or order. Comparisons and divisions depend on it (signed: blt bge divs, unsigned: bcs bcc divu).
- An array index [1..n] gives an extra `subq #1` that [0..n-1] does not give: if a solution used the other bounds, adjust the index expression.
- Passing a value needs compatible types; one type name on both sides. A value parameter of a record or array type is copied by the called procedure.
- Variables, types and procedures of other modules come from their .DEF files: module/M2.DEF holds the shared game data and types (Bild, Feld, Figur, ...). The raw draft
  already imports the variables; add the types you need to the import. Never declare a gXXXXX again that another .DEF has. A comment at the top lists names that are only
  a part of a larger variable: use an index or a field there (with the right index it gives the same code).
- Procedures of other modules: use the header in their .DEF file. If a type there does not fit your call, convert at the call; do not change other modules.
- `FORWARD` does not exist: in this compiler procedures may call later ones.

Never: commit, merge, reset, stash; edit src/, werkzeuge/, re/, Makefile, vorlagen/, compiler/ or the files of other modules; use CODE or SETREG.
If you cannot finish, leave your best state in module/{name}.MOD and module/{name}.DEF and stop: the next attempt continues from there.
"""


@dataclass
class StModula2:
    repo: Path
    run_dir: Path
    max_bytes: int = 0                 # größere Aufgaben auslassen (0 = alle)
    module: tuple[str, ...] = ()       # Module, die als Ganzes zusammengesetzt werden sollen (Aufgabe = Modulname)
    make_timeout_s: int = 180
    author: str = ""
    haupt: StModula2 | None = None     # gesetzt = paralleler Arbeiter im eigenen Worktree; Treffer gehen in den Hauptordner
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _vorgabe: dict[str, bytes] = field(default_factory=dict, repr=False)

    # ---- parallele Arbeiter
    def arbeiter(self, ordner: Path) -> StModula2:
        """Adapter mit eigenem Worktree `ordner` (losgelöster HEAD). Nicht eingechecktes Material wird hineinkopiert."""
        wurzel = Path(self._git("rev-parse", "--show-toplevel").stdout.strip())
        if not (ordner / ".git").exists():
            self._git("worktree", "prune")
            self._git("worktree", "add", "-q", "--detach", str(ordner), "HEAD")
        repo = ordner / self.repo.resolve().relative_to(wurzel.resolve())
        for d in FREMD:
            if (self.repo / d).is_dir() and not (repo / d).exists():
                shutil.copytree(self.repo / d, repo / d)
        a = StModula2(repo=repo, run_dir=self.run_dir, max_bytes=self.max_bytes, module=self.module, make_timeout_s=self.make_timeout_s,
                      author=self.author, haupt=self)
        a._angleichen()
        return a

    def _angleichen(self) -> None:
        """Worktree auf den Stand des Hauptordners bringen (Treffer der anderen Arbeiter); Reste eines Abbruchs weg."""
        self._aufraeumen()
        self._git("checkout", "-q", "--detach", self.haupt._git("rev-parse", "HEAD").stdout.strip())

    # ---- Aufgaben
    def tasks(self) -> list[Task]:
        k = json.loads((self.repo / "re/karte.json").read_text(encoding="utf-8"))
        innen: dict[str, int] = {}
        for o in k:
            if o.get("aussen"):
                innen[o["aussen"]] = innen.get(o["aussen"], 0) + o["groesse"]
        out = []
        for o in k:
            if o["art"] not in ("spiel", "rumpf") or o.get("aussen"):
                continue
            t = Task(id=o["name"], unit=o["modul"], name=o["name"], size=o["groesse"] + innen.get(o["name"], 0))
            if self._committed(t.name):
                t.status = Status.MATCHED
            elif self.max_bytes and t.size > self.max_bytes:
                continue
            out.append(t)
        wo = {o["adr"]: o["modul"] for o in k}
        for m in self.module:
            teile = [o for o in k if o["modul"] == m and o["art"] in ("spiel", "rumpf")]
            ruft = {wo.get(z) for o in teile for z in o.get("ruft", [])} - {m}      # deren Prozedurköpfe müssen feststehen
            t = Task(id=m, unit=m, name=m, size=sum(o["groesse"] for o in teile), nach=tuple(x for x in self.module if x in ruft))
            if self._committed(m):
                t.status = Status.MATCHED
            out.append(t)
        return out

    def _dateien(self, name: str) -> list[str]:
        """Ergebnisdateien einer Aufgabe, die erste ist die maßgebliche."""
        if name in self.module and not (self.repo / f"module/{name}.DEF").exists():
            return [f"module/{name}.MOD"]                     # Hauptprogramm
        return [f"module/{name}.MOD", f"module/{name}.DEF"] if name in self.module else [f"src/{name}.MOD"]

    def _committed(self, name: str) -> bool:
        """Gesichert wird nur nach bestandener Prüfung, deshalb gilt: eingecheckt = gelöst."""
        return subprocess.run(["git", "cat-file", "-e", f"HEAD:./{self._dateien(name)[0]}"], cwd=self.repo,
                              capture_output=True).returncode == 0

    # ---- Auftrag
    def packet(self, task: Task, history: list[str]) -> str:
        if self.haupt:
            self._angleichen()
        if task.name in self.module:
            return self._modulauftrag(task, history)
        r = self._make("packet", f"FN={task.name}")
        if r.returncode:
            raise RuntimeError(f"Arbeitspaket {task.name}: {r.stderr[-800:]}")
        idiome = (self.repo / "re/IDIOMS.md").read_text(encoding="utf-8")
        hist = ""
        if history:
            hist = "\n## Earlier attempts on this procedure (checker output, newest last)\n\n" + "\n\n---\n\n".join(
                h[-1500:] for h in history[-3:])
        alt = self._entwurf(task)
        if alt:
            hist += f"\n\n## Draft of the last attempt\n```\n{alt[:6000]}\n```"
        regeln = RULES
        if task.name.startswith("Rumpf"):                     # Modulrumpf: keine eigene Prozedur
            for a, b in RUMPF:
                if a not in regeln:
                    raise RuntimeError(f"RULES passt nicht mehr zu RUMPF: {a}")
                regeln = regeln.replace(a, b)
        head = regeln.format(name=task.name, size=task.size, repo=self.repo)
        text = (f"{head}{hist}\n\n# Work packet\n\n{r.stdout}\n\n{idiome}\n\n"
                f"Now write a first draft to src/{task.name}.MOD right away and run `make match FN={task.name}`. Think after the first result.\n")
        (self.repo / AUFTRAG).write_text(text, encoding="utf-8")
        return text

    def _modulauftrag(self, task: Task, history: list[str]) -> str:
        """Rohentwurf oder letzten Stand bereitlegen; der Auftrag nennt die Köpfe der exportierten Prozeduren."""
        r = self._make("entwurf", f"M={task.name}")
        if r.returncode:
            raise RuntimeError(f"Rohentwurf {task.name}: {(r.stdout + r.stderr)[-800:]}")
        roh = self.repo / f"module/{task.name}.ROH"
        alt = sorted(self.run_dir.glob(f"*-{task.name}-*/{task.name}.MOD"), key=lambda p: p.stat().st_mtime)
        shutil.copy2(alt[-1] if alt else roh, self.repo / f"module/{task.name}.MOD")
        if alt and (alt[-1].parent / f"{task.name}.DEF").exists():
            shutil.copy2(alt[-1].parent / f"{task.name}.DEF", self.repo / f"module/{task.name}.DEF")
        roh.unlink()
        self._vorgabe = {task.name: (self.repo / f"module/{task.name}.MOD").read_bytes()}
        d = self.repo / f"module/{task.name}.DEF"
        koepfe = "\n".join(z for z in r.stdout.splitlines() if z.startswith("PROCEDURE"))
        hist = "\n## State after the last attempt (checker output)\n" + history[-1][-2000:] + "\n" if history else ""
        text = (MODUL.format(name=task.name, size=task.size, repo=self.repo) + hist
                + f"\n## Exported procedures (called by other modules), headers as in the single solutions\n{koepfe}\n"
                + (f"\n## module/{task.name}.DEF\n```\n{d.read_text(encoding='utf-8')}\n```\n" if d.exists() else
                   f"\n## {task.name} is the MAIN PROGRAM\nIt starts with `MODULE {task.name};` (not IMPLEMENTATION) and has no .DEF file: do not create one, skip step 1. Its own variables are already declared at the top of the draft.\n")
                + f"\nStart now: read module/{task.name}.MOD, then edit it in place and run `make modul M={task.name}`.\n")
        (self.repo / AUFTRAG).write_text(text, encoding="utf-8")
        return text

    def lebenszeichen(self, task: Task, log: str) -> bool:
        """Arbeitet die Sitzung am Ergebnis? Quelldatei da oder schon etwas übersetzt. (117 Versuche am 06./07.12.: Wer nach
        25 min beides nicht hatte, traf nie; nur auf die Quelldatei zu achten hätte bei 15 min zehn Treffer gekostet.)"""
        return (self.repo / self._dateien(task.name)[0]).exists() or re.search(r"\bmake (-s )?(match|tpc)\b", log) is not None

    def entwurf_da(self, task: Task) -> bool:
        """Hat die Sitzung schon etwas geschrieben? Bei Modulen liegt anfangs ein Entwurf bereit, dort zählt erst eine Änderung daran."""
        p = self.repo / self._dateien(task.name)[0]
        return p.exists() and p.read_bytes() != self._vorgabe.get(task.name)

    def _entwurf(self, task: Task) -> str:
        e = sorted(self.run_dir.glob(f"*/{task.name}.MOD"), key=lambda p: p.stat().st_mtime)
        return e[-1].read_text(encoding="utf-8", errors="replace") if e else ""

    # ---- Prüfer
    def verify(self, task: Task) -> Check:
        if task.name in self.module:                          # nur mit den eigenen Dateien prüfen: gesichert werden auch nur diese (M6 traf am 08.12. dank einer Änderung an M3A)
            fremd = [f for f in self._git("diff", "--name-only", "--relative", "HEAD", "--", "module").stdout.split() if f not in self._dateien(task.name)]
            if fremd:
                d = self.run_dir / "fremde-aenderungen"; d.mkdir(parents=True, exist_ok=True)
                (d / f"{task.name}.diff").write_text(self._git("diff", "HEAD", "--", *fremd).stdout, encoding="utf-8")
                self._git("checkout", "HEAD", "--", *fremd)
        r = self._make("modul", f"M={task.name}") if task.name in self.module else self._make("match", f"FN={task.name}")
        if task.name in self.module and fremd:
            r.stdout = f"Changes to files of other modules were undone before this check ({', '.join(fremd)}); the diff is kept for a human.\n" + r.stdout
        return parse_match(r.stdout + r.stderr, task.name)

    # ---- Sichern / Zurücksetzen
    def secure(self, task: Task, attempt_id: str) -> str:
        dateien = self._dateien(task.name)
        if self.haupt:
            with self.haupt.lock:                             # Commits nacheinander
                for d in dateien:
                    shutil.copy2(self.repo / d, self.haupt.repo / d)
                commit = self.haupt.secure(task, attempt_id)
            self._aufraeumen()
            return commit
        self._git("add", "--", *dateien)
        args = ["commit", "-q", "-m", f"{self.repo.name}: {task.name} byte-gleich ({task.size} B)\n\nVersuch: {attempt_id}"]
        self._git(*args, *([f"--author={self.author}"] if self.author else []), "--", *dateien)
        self._aufraeumen()
        return self._git("rev-parse", "--short", "HEAD").stdout.strip()

    def archive(self, task: Task, attempt_id: str) -> str:
        d = self.run_dir / attempt_id
        d.mkdir(parents=True, exist_ok=True)
        for rel in self._neu():
            shutil.copy2(self.repo / rel, d / Path(rel).name)
        if task.name in self.module:                          # die .DEF ist schon eingecheckt, also keine neue Datei
            for rel in self._dateien(task.name):
                if (self.repo / rel).exists():
                    shutil.copy2(self.repo / rel, d / Path(rel).name)
        (d / "aenderungen.diff").write_text(self._git("diff", "HEAD", "--", *self._ordner()).stdout, encoding="utf-8")
        self._aufraeumen()
        return str(d)

    def _ordner(self) -> list[str]:
        return [d for d in SICHERN if (self.repo / d).is_dir()]

    def _neu(self) -> list[str]:
        return self._git("ls-files", "--others", "--exclude-standard", "--", *self._ordner()).stdout.splitlines()

    def _aufraeumen(self) -> None:
        self._git("checkout", "HEAD", "--", *self._ordner())
        for rel in self._neu():
            (self.repo / rel).unlink(missing_ok=True)

    # ---- Hilfen
    def _make(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["make", "-s", *args], cwd=self.repo, capture_output=True, text=True,
                              timeout=self.make_timeout_s, stdin=subprocess.DEVNULL)

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, check=True)


def parse_match(out: str, name: str) -> Check:
    """Urteil steht in der Zeile 'ergebnis <name>: …'. Fehlt sie, ist das Werkzeug kaputt, nicht der Agent."""
    m = re.search(rf"^ergebnis {re.escape(name)}: (MATCH|DIFFER)$", out, re.M)
    if m is None or "Traceback (most recent call last)" in out:
        return Check(Verdict.ERROR, detail=out[-3000:])
    return Check(Verdict.MATCH if m.group(1) == "MATCH" else Verdict.DIFFER, detail=out[-3000:])
