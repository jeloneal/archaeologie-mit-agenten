"""Schnittstellen, die Adapter und Harness erfüllen."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Protocol

from .model import Ending, Task, Tier, Verdict


# Vom Aufseher gesetzt, wenn der Mensch einen parallelen Lauf abbricht (Strg+C erreicht nur den Hauptthread): die
# Harnesses beenden dann ihre Sitzung mit Ending.OPERATOR.
ABBRUCH = threading.Event()


@dataclass
class Session:
    """Ergebnis einer Agentensitzung (ohne Urteil: das fällt der Prüfer)."""
    ending: Ending
    seconds: float
    cost: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    log: str = ""                 # Pfad zum Sitzungsprotokoll
    waited_s: float = 0.0         # davon auf einen freien Platz am Modell gewartet; zählt nicht gegen das Zeitbudget
    angehalten: bool = False      # vom Harness unterbrochen, um in derselben Sitzung zum Entwurf aufzufordern
    retry_after_s: int = 0        # >0: Stufe so lange pausieren (z. B. Abo-Limit erreicht)


@dataclass
class Check:
    verdict: Verdict
    detail: str = ""              # Prüferausgabe (für die nächste Stufe)
    extra: dict = field(default_factory=dict)  # z. B. Abdeckung bei `behavior`


class Adapter(Protocol):
    """Plattform- und variantenspezifischer Teil."""

    def tasks(self) -> list[Task]: ...
    def packet(self, task: Task, history: list[str]) -> str: ...      # Auftrag inkl. Arbeitspaket und Geschichte
    def verify(self, task: Task) -> Check: ...                        # deterministisch, ohne Modell
    def secure(self, task: Task, attempt_id: str) -> str: ...         # Treffer sichern, z. B. Commit-ID
    def archive(self, task: Task, attempt_id: str) -> str: ...        # Entwurf ohne Treffer beiseitelegen, Stand zurücksetzen


class Harness(Protocol):
    """Startet genau eine Agentensitzung für einen Auftrag und hält das Budget der Stufe ein."""

    def run(self, task: Task, prompt: str, tier: Tier) -> Session: ...
