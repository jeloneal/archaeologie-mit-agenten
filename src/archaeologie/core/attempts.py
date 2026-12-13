"""Ursache eines Versuchs bestimmen und entscheiden, ob er zählt (Grundsatz 6)."""
from __future__ import annotations

from .model import Attempt, Cause, Ending, Tier, Verdict


def classify(ending: Ending, verdict: Verdict) -> Cause:
    """Ursache aus Sitzungsende und Prüferurteil. Ein Treffer ist immer ein Treffer, egal wie die Sitzung endete
    (Grundsatz 2: der Aufseher prüft auch nach einem Abbruch)."""
    if verdict is Verdict.MATCH:
        return Cause.NONE
    if verdict is Verdict.ERROR or ending is Ending.INFRA:
        return Cause.INFRA
    if ending is Ending.OPERATOR:
        return Cause.OPERATOR
    if ending is Ending.BUDGET:
        return Cause.BUDGET
    return Cause.MODEL


def counts(cause: Cause, tier: Tier, earlier: list[Attempt]) -> bool:
    """Zählt dieser Versuch gegen max_attempts? `earlier` = frühere Versuche derselben Aufgabe in derselben Stufe."""
    if cause is Cause.MODEL:
        return True
    if cause is Cause.BUDGET:
        if tier.budget_counts:
            return True
        budget_before = sum(1 for a in earlier if a.cause is Cause.BUDGET)
        return budget_before + 1 > tier.max_budget_endings
    return False


def counted(attempts: list[Attempt], task: str, tier: str) -> int:
    return sum(1 for a in attempts if a.task == task and a.tier == tier and a.counts)
