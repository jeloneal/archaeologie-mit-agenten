"""Protokoll aller Versuche als JSON-Zeilen. Wird nur angehängt, nie überschrieben."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from .model import Attempt, Cause, Ending, Verdict


class Journal:
    def __init__(self, path: Path):
        self.path, self._lock = path, threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, a: Attempt) -> None:
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(a.to_json(), ensure_ascii=False) + "\n")

    def load(self) -> list[Attempt]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            d["ending"], d["verdict"], d["cause"] = Ending(d["ending"]), Verdict(d["verdict"]), Cause(d["cause"])
            out.append(Attempt(**d))
        return out

    def cost_on(self, tier: str, day: str) -> float:
        """Kosten einer Stufe an einem Kalendertag (day = 'YYYY-MM-DD')."""
        return sum(a.cost for a in self.load() if a.tier == tier and a.started.startswith(day))
