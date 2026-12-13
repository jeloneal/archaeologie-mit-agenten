"""Budget- und Infrastruktur-Erkennung des Harness (ohne opencode, mit Shell-Befehlen als Attrappe)."""
from archaeologie.core.model import Ending, Tier
from archaeologie.harness.opencode import run_bounded


def tier(seconds, cost=0.0):
    return Tier("local", time_budget_s=seconds, max_attempts=2, cost_budget=cost)


def test_done(tmp_path):
    s = run_bounded(["sh", "-c", "echo fertig"], tmp_path, tmp_path / "a.log", tier(10), poll_s=1)
    assert s.ending is Ending.DONE and "fertig" in (tmp_path / "a.log").read_text()


def test_time_budget_kills_group(tmp_path):
    s = run_bounded(["sh", "-c", "sleep 30 & sleep 30"], tmp_path, tmp_path / "b.log", tier(1), poll_s=1)
    assert s.ending is Ending.BUDGET and s.seconds < 15


def test_provider_error_is_infra(tmp_path):
    s = run_bounded(["sh", "-c", "echo 'Error: Model unavailable'"], tmp_path, tmp_path / "c.log", tier(10), poll_s=1)
    assert s.ending is Ending.INFRA


def test_cost_budget(tmp_path):
    s = run_bounded(["sleep", "30"], tmp_path, tmp_path / "d.log", tier(60, cost=1.0), cost_of=lambda: 1.5, poll_s=1)
    assert s.ending is Ending.BUDGET and s.cost == 1.5
