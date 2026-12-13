"""Kern-Tests mit Attrappen. Jeder Test bildet eine Beobachtung aus docs/ERKENNTNISSE.md nach."""
import datetime as dt

from archaeologie.core.interfaces import Check, Session
from archaeologie.core.journal import Journal
from archaeologie.core.model import Cause, Ending, Status, Task, Tier, Verdict
from archaeologie.core.supervisor import Supervisor, summary

LOCAL = Tier("local", time_budget_s=7200, max_attempts=2)
FRONTIER = Tier("frontier", time_budget_s=1800, max_attempts=1, cost_budget=2.0, daily_cost_cap=5.0)
HUMAN = Tier("human", time_budget_s=0, max_attempts=0, human=True)


class FakeAdapter:
    def __init__(self, tasks, verdicts):
        self._tasks, self.verdicts = tasks, verdicts      # verdicts: task id -> Liste von Urteilen je Versuch
        self.secured, self.archived, self.packets = [], [], []

    def tasks(self):
        return self._tasks

    def packet(self, task, history):
        self.packets.append((task.id, list(history)))
        return f"Auftrag {task.id}"

    def verify(self, task):
        return Check(self.verdicts[task.id].pop(0), detail=f"Diff von {task.id}")

    def secure(self, task, aid):
        self.secured.append(task.id)
        return f"commit-{len(self.secured)}"

    def archive(self, task, aid):
        self.archived.append(task.id)
        return ""


class FakeHarness:
    def __init__(self, endings, cost=0.0):
        self.endings, self.cost, self.runs = endings, cost, []

    def run(self, task, prompt, tier):
        self.runs.append(task.id)
        return Session(self.endings.pop(0), seconds=60, cost=self.cost)


def make(tmp_path, tasks, verdicts, local_endings, frontier_endings=(), frontier_cost=2.0):
    clock = lambda: dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.timezone.utc)  # noqa: E731
    adapter = FakeAdapter(tasks, verdicts)
    harn = {"local": FakeHarness(list(local_endings)), "frontier": FakeHarness(list(frontier_endings), frontier_cost)}
    sup = Supervisor(adapter, harn, [LOCAL, FRONTIER, HUMAN], Journal(tmp_path / "versuche.jsonl"),
                     clock=clock, log=lambda s: None)
    return sup, adapter, harn


def test_match_after_budget_abort_is_secured(tmp_path):
    """CureWounds-Fall: Zeitlimit kam nach dem Treffer, vor dem Commit. Der Aufseher prüft selbst und sichert."""
    t = Task("ovl04:0401", "ovl04", "CureWounds", 271)
    sup, ad, _ = make(tmp_path, [t], {t.id: [Verdict.MATCH]}, [Ending.BUDGET])
    sup.run()
    a = sup.journal.load()[0]
    assert a.verdict is Verdict.MATCH and a.cause is Cause.NONE and a.secured == "commit-1"
    assert t.status is Status.MATCHED and ad.secured == [t.id]


def test_budget_abort_does_not_count_until_limit(tmp_path):
    t = Task("a:1", "a", "X", 100)
    sup, _, harn = make(tmp_path, [t], {t.id: [Verdict.DIFFER] * 4},
                        [Ending.BUDGET, Ending.BUDGET, Ending.BUDGET, Ending.DONE])
    sup.run(max_attempts=4)
    h = sup.journal.load()
    # zwei Budget-Abbrüche frei, der dritte zählt, der vierte (Modell) zählt: dann ist local erschöpft
    assert [a.counts for a in h] == [False, False, True, True]
    assert sup.tier_of(t, h).name == "frontier"


def test_infra_never_counts(tmp_path):
    t = Task("a:1", "a", "X", 100)
    sup, _, _ = make(tmp_path, [t], {t.id: [Verdict.ERROR, Verdict.DIFFER]}, [Ending.INFRA, Ending.DONE])
    sup.run(max_attempts=2)
    h = sup.journal.load()
    assert [(a.cause, a.counts) for a in h] == [(Cause.INFRA, False), (Cause.MODEL, True)]


def test_escalation_carries_history_and_respects_cost_cap(tmp_path):
    a, b = Task("a:1", "a", "A", 100), Task("a:2", "a", "B", 200)
    sup, ad, harn = make(tmp_path, [a, b],
                         {a.id: [Verdict.DIFFER] * 3, b.id: [Verdict.DIFFER] * 3},
                         [Ending.DONE] * 4, [Ending.DONE] * 2, frontier_cost=4.0)
    sup.run()
    h = sup.journal.load()
    # je 2 lokale Versuche, dann frontier: nach einem Versuch für 4,0 passt kein weiterer (Budget 2,0) unter den Deckel 5,0
    assert [x.tier for x in h].count("local") == 4
    assert [x.tier for x in h].count("frontier") == 1
    frontier_packet = [p for p in ad.packets if p[0] == a.id][-1]
    assert frontier_packet[1] == ["Diff von a:1", "Diff von a:1"]     # Geschichte der gescheiterten Versuche
    assert a.status is Status.WAITING_HUMAN


def test_small_tasks_first_and_one_task_per_session(tmp_path):
    big, small = Task("a:2", "a", "Gross", 2000), Task("a:1", "a", "Klein", 50)
    sup, _, harn = make(tmp_path, [big, small], {small.id: [Verdict.MATCH], big.id: [Verdict.MATCH]},
                        [Ending.DONE, Ending.DONE])
    sup.run()
    assert harn["local"].runs == ["a:1", "a:2"]
    s = summary([big, small], sup.journal.load())
    assert s["matched"] == 2 and s["bytes_matched"] == 2050


def test_journal_restores_state(tmp_path):
    t = Task("a:1", "a", "X", 100)
    sup, _, _ = make(tmp_path, [t], {t.id: [Verdict.MATCH]}, [Ending.DONE])
    sup.run()
    t2 = Task("a:1", "a", "X", 100)
    sup2, _, harn2 = make(tmp_path, [t2], {t2.id: []}, [])
    sup2.run()
    assert t2.status is Status.MATCHED and harn2["local"].runs == []


def test_abhaengige_aufgabe_wartet(tmp_path):
    """Die kleinere Aufgabe B kommt erst nach A; bleibt A ungelöst, wird B gar nicht begonnen."""
    a, b = Task(id="A", unit="M", name="A", size=900), Task(id="B", unit="M", name="B", size=10, nach=("A", "woanders"))
    h = FakeHarness([Ending.DONE, Ending.DONE]); ad = FakeAdapter([a, b], {"A": [Verdict.MATCH], "B": [Verdict.MATCH]})
    Supervisor(ad, {"local": h}, [LOCAL, HUMAN], Journal(tmp_path / "j1.jsonl"), log=lambda s: None).run()
    assert h.runs == ["A", "B"]
    a, b = Task(id="A", unit="M", name="A", size=900), Task(id="B", unit="M", name="B", size=10, nach=("A",))
    h = FakeHarness([Ending.DONE] * 2); ad = FakeAdapter([a, b], {"A": [Verdict.DIFFER] * 2, "B": []})
    Supervisor(ad, {"local": h}, [LOCAL, HUMAN], Journal(tmp_path / "j2.jsonl"), log=lambda s: None).run()
    assert h.runs == ["A", "A"]
