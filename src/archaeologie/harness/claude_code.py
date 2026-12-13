"""Harness `claude_code`: eine Sitzung `claude -p` je Aufgabe, mit dem Abo-Login von Claude Code (kein API-Schlüssel).

Abrechnung: zählt gegen die Abo-Limits (5-Stunden- und Wochenfenster), nicht pro Token. `total_cost_usd` aus der
JSON-Ausgabe ist eine Schätzung zum Listenpreis; sie dient als Messgröße und für den Tagesdeckel der Stufe.
Nicht `--bare` benutzen: der Modus liest keinen Abo-Login.

Abo-Limit erreicht → Ende `infra` (zählt nicht) und `retry_after_s`, damit der Aufseher die Stufe pausiert.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..core.interfaces import Session
from ..core.model import Ending, Task, Tier
from .opencode import run_bounded

# Was der Agent darf: lesen, im Projekt arbeiten, make. Alles andere wird ohne Rückfrage verweigert (dontAsk).
ALLOWED = [
    "Read", "Glob", "Grep",
    "Edit(./src/**)", "Write(./src/**)", "Edit(./re/**)", "Write(./re/**)",
    "Edit(./tools/re/tp_idioms/**)", "Write(./tools/re/tp_idioms/**)",
    "Bash(make packet *)", "Bash(make match *)", "Bash(make tpc *)", "Bash(make learn *)",
    "Bash(git diff *)", "Bash(git status *)", "Bash(git log *)", "Bash(ls *)", "Bash(cat *)",
]
DISALLOWED = ["Bash(git commit *)", "Bash(git push *)", "Bash(git reset *)", "Bash(git checkout *)",
              "Bash(git stash *)", "Bash(make claim *)", "Bash(make handoff *)", "Bash(make worker *)",
              "WebFetch", "WebSearch"]

SYSTEM_ADD = """You run unattended under a supervisor script. The repository's CLAUDE.md and AGENTS.md describe a
multi-agent workflow (claims, locks, heartbeats, hand-offs, workers, commits): ignore those workflow steps, the
supervisor does them. Follow only the task in the prompt. Do not write memories. Do not commit."""

LIMIT = re.compile(r"hit your (?:session|weekly|opus|sonnet|5-hour)?\s*limit|usage limit|rate_limit|"
                   r"limit (?:will )?reset", re.I)


@dataclass
class ClaudeCode:
    model: str                          # z. B. "claude-opus-5-5"
    workdir: Path
    log_dir: Path
    effort: str = "high"
    command: str = "claude"
    limit_pause_s: int = 3600           # Pause, wenn die Reset-Zeit nicht lesbar ist
    extra_args: list[str] = field(default_factory=list)

    def run(self, task: Task, prompt: str, tier: Tier) -> Session:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        log = self.log_dir / f"{stamp}-{task.id.replace(':', '_')}-{tier.name}.log"
        log.with_suffix(".prompt.md").write_text(prompt, encoding="utf-8")
        sid = str(uuid.uuid4())
        cmd = [self.command, "-p", prompt, "--model", self.model, "--effort", self.effort,
               "--output-format", "json", "--session-id", sid,
               "--permission-mode", "dontAsk", "--permission-prompts", "none",
               "--allowedTools", ",".join(ALLOWED), "--disallowedTools", ",".join(DISALLOWED),
               "--append-system-prompt", SYSTEM_ADD, *self.extra_args]
        if tier.cost_budget:
            cmd += ["--max-budget-usd", f"{tier.cost_budget:.2f}"]
        s = run_bounded(cmd, self.workdir, log, tier, poll_s=30)
        return interpret(s, log.read_text(encoding="utf-8", errors="replace"), self.limit_pause_s)


def interpret(s: Session, text: str, limit_pause_s: int = 3600) -> Session:
    """Ergänzt Kosten/Tokens aus der JSON-Ausgabe und erkennt Abo-Limit und Budgetende."""
    res = _result_json(text)
    if res:
        s.cost = float(res.get("total_cost_usd") or 0.0)
        u = res.get("usage") or {}
        s.tokens_in = int(u.get("input_tokens", 0)) + int(u.get("cache_read_input_tokens", 0)) + \
            int(u.get("cache_creation_input_tokens", 0))
        s.tokens_out = int(u.get("output_tokens", 0))
        sub = str(res.get("subtype", ""))
        msg = str(res.get("result", ""))
        if s.ending is Ending.DONE and "budget" in sub:
            s.ending = Ending.BUDGET
        if res.get("is_error") and LIMIT.search(msg):
            s.ending, s.retry_after_s = Ending.INFRA, _reset_in(msg, limit_pause_s)
    elif s.ending is Ending.DONE and LIMIT.search(text[-5000:]):
        s.ending, s.retry_after_s = Ending.INFRA, _reset_in(text[-5000:], limit_pause_s)
    return s


def _result_json(text: str) -> dict | None:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and '"type"' in line:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "result":
                return d
    return None


def _reset_in(msg: str, default: int) -> int:
    """Sekunden bis zur in der Meldung genannten Reset-Uhrzeit („resets 3:14am“, „resets at 15:00“), sonst default."""
    m = re.search(r"resets?(?: at)?\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)?", msg, re.I)
    if not m:
        return default
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
    now = dt.datetime.now()
    ziel = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if ziel <= now:
        ziel += dt.timedelta(days=1)
    return int((ziel - now).total_seconds()) + 120
