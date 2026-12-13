"""Datenmodell: Aufgaben, Urteile, Ursachen, Versuche, Stufen."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class Verdict(str, Enum):
    MATCH = "match"      # Prüfer: bewiesen (Bytes gleich bzw. 0 Abweichungen bei ausreichender Abdeckung)
    DIFFER = "differ"    # Prüfer: lief, aber nicht gleich
    ERROR = "error"      # Prüfer konnte nicht urteilen (Übersetzungsfehler zählt als DIFFER, Werkzeugfehler hier)


class Ending(str, Enum):
    """Wie die Sitzung endete (unabhängig vom Urteil)."""
    DONE = "done"          # Agent hat selbst beendet
    BUDGET = "budget"      # Zeit- oder Kostenbudget erschöpft, vom Aufseher abgebrochen
    INFRA = "infra"        # Modellserver/Harness nicht erreichbar, Absturz des Harness
    OPERATOR = "operator"  # vom Menschen abgebrochen


class Cause(str, Enum):
    """Warum ein Versuch ohne Treffer blieb; bestimmt, ob er zählt."""
    NONE = "none"          # Treffer
    MODEL = "model"        # Modell hat sein Budget nicht gebraucht oder nicht getroffen
    BUDGET = "budget"      # Budget lief ab, kein Treffer
    INFRA = "infra"        # Infrastruktur oder Prüfer-Werkzeug
    OPERATOR = "operator"


class Status(str, Enum):
    OPEN = "open"
    MATCHED = "matched"
    WAITING_HUMAN = "waiting_human"


@dataclass
class Task:
    id: str                      # z. B. "ovl04:0401"
    unit: str                    # z. B. "ovl04"
    name: str
    size: int                    # Bytes (Schätzung bis zum Treffer)
    status: Status = Status.OPEN
    nach: tuple[str, ...] = ()            # erst beginnen, wenn diese Aufgaben gelöst sind (sofern sie zum selben Lauf gehören)
    tier: str = ""               # aktuelle Stufe; leer = niedrigste


@dataclass
class Tier:
    name: str                    # "local", "frontier", "human"
    time_budget_s: int           # je Versuch
    max_attempts: int            # zählende Versuche, bevor die Aufgabe aufsteigt
    cost_budget: float = 0.0     # je Versuch (0 = keine Kosten, z. B. lokal)
    daily_cost_cap: float = 0.0  # je Kalendertag über alle Versuche dieser Stufe
    budget_counts: bool = False  # zählt ein Budget-Abbruch als Versuch?
    max_budget_endings: int = 2  # ... aber höchstens so viele Budget-Abbrüche je Aufgabe, dann zählen sie doch
    human: bool = False          # Stufe ohne Agent: Aufgabe wartet auf den Menschen
    fenster: str = ""            # "HH:MM-HH:MM" (Ortszeit, darf über Mitternacht gehen); leer = immer
    fruehpruefung_s: int = 0     # ohne Lebenszeichen (Adapter.lebenszeichen) nach dieser Zeit abbrechen; 0 = aus
    entwurf_s: int = 0                   # ohne Entwurf nach so vielen Sekunden: Sitzung anhalten und zum Schreiben auffordern (kein Abbruch)
    max_per_24h: int = 0         # höchstens so viele Versuche dieser Stufe in 24 h (0 = unbegrenzt)


@dataclass
class Attempt:
    id: str                      # eindeutig, mit Zeitstempel (nie überschreiben)
    task: str
    tier: str
    started: str                 # ISO-Zeit
    seconds: float
    ending: Ending
    verdict: Verdict
    cause: Cause
    counts: bool                 # zählt gegen max_attempts der Stufe
    cost: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    secured: str = ""            # z. B. Commit-ID, wenn der Treffer gesichert wurde
    notes: str = ""
    extra: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        d = asdict(self)
        for k in ("ending", "verdict", "cause"):
            d[k] = d[k].value
        return d
