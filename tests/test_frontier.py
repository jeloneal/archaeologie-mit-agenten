"""Frontier-Stufe (M2): Auswertung der claude-JSON-Ausgabe, Zeitfenster, 24-h-Grenze, Pause bei Abo-Limit."""
import datetime as dt
import json

from archaeologie.core.interfaces import Check, Session
from archaeologie.core.journal import Journal
from archaeologie.core.model import Cause, Ending, Task, Tier, Verdict
from archaeologie.core.supervisor import Supervisor, in_window
from archaeologie.harness.claude_code import interpret

OK = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                 "total_cost_usd": 1.73, "usage": {"input_tokens": 1200, "cache_read_input_tokens": 800000,
                                                   "cache_creation_input_tokens": 40000, "output_tokens": 30000}})
LIMIT = json.dumps({"type": "result", "subtype": "success", "is_error": True,
                    "result": "You've hit your session limit · resets 3:14am", "total_cost_usd": 0})
BUDGET = json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "result": "",
                     "total_cost_usd": 5.02, "usage": {}})


def test_interpret_cost_tokens():
    s = interpret(Session(Ending.DONE, 100), "Lärm\n" + OK + "\n")
    assert s.cost == 1.73 and s.tokens_in == 841200 and s.tokens_out == 30000 and s.ending is Ending.DONE


def test_interpret_limit_pauses():
    s = interpret(Session(Ending.DONE, 5), LIMIT)
    assert s.ending is Ending.INFRA and 0 < s.retry_after_s <= 24 * 3600 + 120


def test_interpret_budget():
    assert interpret(Session(Ending.DONE, 50), BUDGET).ending is Ending.BUDGET


def test_window():
    d = dt.datetime(2026, 12, 6)
    assert in_window("23:00-07:00", d.replace(hour=2)) and in_window("23:00-07:00", d.replace(hour=23, minute=30))
    assert not in_window("23:00-07:00", d.replace(hour=12))
    assert in_window("09:00-17:00", d.replace(hour=9)) and not in_window("09:00-17:00", d.replace(hour=17))


class OneTask:
    def __init__(self, verdicts):
        self.v = verdicts

    def tasks(self):
        return [Task("a:1", "a", "X", 100, tier="frontier")]

    def packet(self, task, history):
        return "p"

    def verify(self, task):
        return Check(self.v.pop(0))

    def secure(self, task, aid):
        return "c"

    def archive(self, task, aid):
        return ""


class Harn:
    def __init__(self, sessions):
        self.s, self.runs = sessions, 0

    def run(self, task, prompt, tier):
        self.runs += 1
        return self.s.pop(0)


def sup(tmp_path, hour, tier, sessions, verdicts):
    clock = lambda: dt.datetime(2026, 12, 6, hour, 0, tzinfo=dt.timezone.utc)  # noqa: E731
    h = Harn(sessions)
    local = Tier("local", 7200, 2)
    s = Supervisor(OneTask(verdicts), {"frontier": h}, [local, tier, Tier("human", 0, 0, human=True)],
                   Journal(tmp_path / "v.jsonl"), clock=clock, log=lambda m: None)
    return s, h


def test_window_blocks_frontier(tmp_path):
    t = Tier("frontier", 3600, 1, fenster="23:00-07:00")
    s, h = sup(tmp_path, 12, t, [], [])
    s.run()
    assert h.runs == 0


def test_limit_pause_then_no_count(tmp_path):
    t = Tier("frontier", 3600, 1)
    s, h = sup(tmp_path, 12, t, [Session(Ending.INFRA, 5, retry_after_s=3600)], [Verdict.DIFFER])
    s.run()
    hist = s.journal.load()
    assert h.runs == 1 and hist[0].cause is Cause.INFRA and not hist[0].counts
    assert s.available(t, hist).startswith("pausiert")


def test_max_per_24h(tmp_path):
    t = Tier("frontier", 3600, 5, max_per_24h=2)
    s, h = sup(tmp_path, 12, t, [Session(Ending.DONE, 60)] * 3, [Verdict.DIFFER] * 3)
    s.run()
    assert h.runs == 2
