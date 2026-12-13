"""Adapter `c_port`: Portierung eines C-Programms in kleinen Aufgaben, jede mit eigenem Prüfer (`make pruefe A=<id>`).

Eine Aufgabe ist aufgaben/<id>.toml (dateien = was der Agent ändern darf, nach = Vorgänger, zeilen = grober Umfang) und aufgaben/<id>.md (Auftrag).
Anders als bei der Rekonstruktion gibt es keine Bytes als Vorlage: Was richtig ist, legt allein der Prüfer der Aufgabe fest. Deshalb werden vor jeder
Prüfung alle Änderungen außerhalb der erlaubten Dateien zurückgenommen, auch an Tests und Prüfer.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..core.interfaces import Check
from ..core.model import Task
from .st_modula2 import parse_match

REGELN = """You are working on ONE small task of a C port. A supervisor script runs you, checks the result itself after you stop and commits it if the check passes. You do not commit.

Task: {id}. Working directory: {repo}
Files you may change: {dateien}. Changes to any other file are undone before the check.
This whole task is also in the file AUFTRAG.md: read it again if your context was summarized.

The proof is `make pruefe A={id}`. It must end with `ergebnis {id}: MATCH`. Run it early and often, and fix the FIRST problem it shows.
Work by testing, not by long reasoning: write a first version soon, then let the check tell you what is wrong.
As soon as it says MATCH: stop.

Never: commit, merge, reset, stash; change tests/, werkzeuge/, engine/, patches/ or the Makefile; install anything.
If you cannot finish, leave your best state in the file and stop: the next attempt continues from there.

"""


@dataclass
class CPort:
    repo: Path
    run_dir: Path
    material: tuple[str, ...] = ()     # nicht eingecheckte Ordner, die ein Arbeitsordner braucht
    pruef_timeout_s: int = 1200
    author: str = ""
    haupt: CPort | None = None         # gesetzt = Arbeiter im eigenen Worktree; Treffer gehen in den Hauptordner
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _vorgabe: dict[str, bytes] = field(default_factory=dict, repr=False)

    def arbeiter(self, ordner: Path) -> CPort:
        if not (ordner / ".git").exists():
            self._git("worktree", "prune")
            self._git("worktree", "add", "-q", "--detach", str(ordner), "HEAD")
        for d in self.material:
            if (self.repo / d).is_dir() and not (ordner / d).exists():
                shutil.copytree(self.repo / d, ordner / d)
        return CPort(repo=ordner, run_dir=self.run_dir, material=self.material, pruef_timeout_s=self.pruef_timeout_s, author=self.author, haupt=self)

    def _angleichen(self) -> None:
        self._zuruecksetzen()
        self._git("checkout", "-q", "--detach", self.haupt._git("rev-parse", "HEAD").stdout.strip())

    def _cfg(self, name: str) -> dict:
        return tomllib.loads((self.repo / f"aufgaben/{name}.toml").read_text(encoding="utf-8"))

    def tasks(self) -> list[Task]:
        out = []
        for p in sorted((self.repo / "aufgaben").glob("*.toml")):
            c = self._cfg(p.stem)
            if not c.get("bereit", True):                     # nur vorgemerkt, Auftrag oder Prüfer fehlen noch
                continue
            out.append(Task(id=p.stem, unit=c.get("bereich", ""), name=p.stem, size=int(c.get("zeilen", 100)), nach=tuple(c.get("nach", []))))
        return out

    def packet(self, task: Task, history: list[str]) -> str:
        if self.haupt:
            self._angleichen()
        self._vorpruefung()
        dateien = self._cfg(task.name)["dateien"]
        self._vorgabe = {d: (self.repo / d).read_bytes() if (self.repo / d).exists() else b"" for d in dateien}
        alt = sorted(self.run_dir.glob(f"*-{task.name}-*"), key=lambda p: p.stat().st_mtime)
        if alt:                                                # mit dem Stand des letzten Versuchs weitermachen
            for d in dateien:
                if (alt[-1] / Path(d).name).exists():
                    shutil.copy2(alt[-1] / Path(d).name, self.repo / d)
        text = REGELN.format(id=task.name, repo=self.repo, dateien=", ".join(dateien)) + (self.repo / f"aufgaben/{task.name}.md").read_text(encoding="utf-8")
        if history:
            text += "\n\n## Checker output after the last attempt (the file still has that state)\n" + history[-1][-2000:]
        (self.repo / "AUFTRAG.md").write_text(text, encoding="utf-8")
        return text

    def _vorpruefung(self) -> None:
        """Baut der Ausgangsstand im leeren Arbeitsordner? Sonst bekäme das Modell einen Werkzeugfehler angelastet (08.12.: version.h war nicht eingecheckt)."""
        if not re.search(r"^vorpruefung:", (self.repo / "Makefile").read_text(encoding="utf-8"), re.M):
            return
        subprocess.run(["make", "-s", "clean"], cwd=self.repo, capture_output=True, text=True)
        r = subprocess.run(["make", "-s", "-j8", "vorpruefung"], cwd=self.repo, capture_output=True, text=True, errors="replace", timeout=self.pruef_timeout_s, stdin=subprocess.DEVNULL)
        if r.returncode:
            raise RuntimeError(f"Ausgangsstand baut nicht, kein Versuch begonnen: {(r.stdout + r.stderr)[-800:]}")

    def entwurf_da(self, task: Task) -> bool:
        return any((self.repo / d).exists() and (self.repo / d).read_bytes() != v for d, v in self._vorgabe.items())

    def lebenszeichen(self, task: Task, log: str) -> bool:
        return self.entwurf_da(task) or re.search(r"\bmake (-s )?pruefe\b", log) is not None

    def verify(self, task: Task) -> Check:
        erlaubt = self._cfg(task.name)["dateien"]
        fremd = [f for f in self._geaendert() if f not in erlaubt]
        for f in fremd:
            if self._git("ls-files", "--", f).stdout.strip():
                self._git("checkout", "HEAD", "--", f)
            else:
                (self.repo / f).unlink(missing_ok=True)
        subprocess.run(["make", "-s", "clean"], cwd=self.repo, capture_output=True, text=True)      # nichts aus der Sitzung wiederverwenden
        try:
            r = subprocess.run(["make", "-s", "pruefe", f"A={task.name}"], cwd=self.repo, capture_output=True, text=True, errors="replace",
                               timeout=self.pruef_timeout_s, stdin=subprocess.DEVNULL)
            out = r.stdout + r.stderr
        except subprocess.TimeoutExpired:
            out = f"check did not finish within {self.pruef_timeout_s} s\nergebnis {task.name}: DIFFER"
        c = parse_match(out, task.name)
        if fremd:
            c.detail = f"Changes outside the allowed files were undone before this check: {', '.join(fremd)}\n" + c.detail
            c.extra["fremd"] = fremd
        c.extra["pruefung"] = out[-1500:]
        return c

    def secure(self, task: Task, attempt_id: str) -> str:
        dateien = self._cfg(task.name)["dateien"]
        if self.haupt:
            with self.haupt.lock:
                for d in dateien:
                    (self.haupt.repo / d).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(self.repo / d, self.haupt.repo / d)
                commit = self.haupt.secure(task, attempt_id)
            self._zuruecksetzen()
            return commit
        self._git("add", "--", *dateien)
        self._git("commit", "-q", "-m", f"{task.name}: Prüfer bestanden\n\nVersuch: {attempt_id}", *([f"--author={self.author}"] if self.author else []), "--", *dateien)
        return self._git("rev-parse", "--short", "HEAD").stdout.strip()

    def archive(self, task: Task, attempt_id: str) -> str:
        d = self.run_dir / attempt_id
        d.mkdir(parents=True, exist_ok=True)
        for f in self._cfg(task.name)["dateien"]:
            if (self.repo / f).exists():
                shutil.copy2(self.repo / f, d / Path(f).name)
        self._zuruecksetzen()
        return str(d)

    def _geaendert(self) -> list[str]:
        g = self._git("diff", "--name-only", "HEAD").stdout.split("\n") + self._git("ls-files", "--others", "--exclude-standard").stdout.split("\n")
        return [f for f in g if f]

    def _zuruecksetzen(self) -> None:
        """Nur im Arbeitsordner alles verwerfen; im Hauptordner könnten Änderungen von Hand liegen."""
        if not self.haupt:
            return
        self._git("checkout", "-q", "HEAD", "--", ".")
        for f in self._geaendert():
            (self.repo / f).unlink(missing_ok=True)

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, check=True)
