"""Mehrere Arbeiter: keine doppelten Aufgaben, begrenzte Stufen einzeln, Abbruch, Worktrees."""
import subprocess
import threading
import time

import pytest
from test_st_modula2 import repo
from test_supervisor import FakeAdapter

from archaeologie.core.interfaces import ABBRUCH, Session
from archaeologie.core.journal import Journal
from archaeologie.core.model import Cause, Ending, Status, Task, Tier, Verdict
from archaeologie.core.supervisor import Supervisor
from archaeologie.harness.opencode import run_bounded

LOCAL = Tier("local", time_budget_s=60, max_attempts=2)
HUMAN = Tier("human", time_budget_s=0, max_attempts=0, human=True)


class Zaehler:
    """Harness-Attrappe: merkt sich, welche Aufgaben gleichzeitig laufen."""
    def __init__(self, dauer=0.03):
        self.lock, self.jetzt, self.max, self.runs, self.dauer = threading.Lock(), [], 0, [], dauer

    def run(self, task, prompt, tier):
        with self.lock:
            assert task.id not in self.jetzt
            self.jetzt.append(task.id); self.runs.append(task.id); self.max = max(self.max, len(self.jetzt))
        time.sleep(self.dauer)
        with self.lock:
            self.jetzt.remove(task.id)
        return Session(Ending.DONE, seconds=1)


def bau(tmp_path, n, verdicts, tiers, h, arbeiter=2):
    tasks = [Task(f"a:{i}", "a", f"X{i}", 10 + i) for i in range(n)]
    ad = FakeAdapter(tasks, {t.id: list(verdicts) for t in tasks})
    hs = {t.name: h for t in tiers if not t.human}
    return Supervisor(ad, hs, tiers, Journal(tmp_path / "v.jsonl"), log=lambda s: None, arbeiter=[(ad, hs)] * arbeiter), tasks


def test_zwei_gleichzeitig_jede_aufgabe_einmal(tmp_path):
    h = Zaehler()
    sup, tasks = bau(tmp_path, 8, [Verdict.MATCH], [LOCAL, HUMAN], h)
    assert sup.run() == 8
    assert h.max == 2 and sorted(h.runs) == sorted(t.id for t in tasks) and len(sup.journal.load()) == 8
    assert all(t.status is Status.MATCHED for t in tasks)


def test_anzahl_gilt_fuer_alle_zusammen(tmp_path):
    h = Zaehler()
    sup, _ = bau(tmp_path, 8, [Verdict.MATCH], [LOCAL, HUMAN], h)
    assert sup.run(max_attempts=3) == 3 and len(h.runs) == 3


def test_wartender_arbeiter_und_zweiter_versuch(tmp_path):
    h = Zaehler()
    sup, tasks = bau(tmp_path, 1, [Verdict.DIFFER, Verdict.MATCH], [LOCAL, HUMAN], h)
    assert sup.run() == 2 and h.max == 1 and tasks[0].status is Status.MATCHED


def test_stufe_mit_kosten_nur_einzeln(tmp_path):
    h = Zaehler()
    sup, _ = bau(tmp_path, 3, [Verdict.MATCH], [Tier("frontier", 60, 1, cost_budget=1.0, daily_cost_cap=50.0), HUMAN], h)
    assert sup.run() == 3 and h.max == 1


def test_fehler_eines_arbeiters_beendet_den_lauf(tmp_path):
    h = Zaehler()
    sup, _ = bau(tmp_path, 8, [Verdict.MATCH], [LOCAL, HUMAN], h)
    def kaputt(task, history): raise RuntimeError("Paket")
    sup.adapter.packet = kaputt
    with pytest.raises(RuntimeError, match="Paket"):
        sup.run()
    assert len(h.runs) == 0


def test_abbruch_beendet_sitzung(tmp_path):
    threading.Timer(0.3, ABBRUCH.set).start()
    try:
        s = run_bounded(["sleep", "30"], tmp_path, tmp_path / "x.log", LOCAL)
    finally:
        ABBRUCH.clear()
    assert s.ending is Ending.OPERATOR and s.seconds < 10


def test_worktrees_sichern_in_den_hauptordner(tmp_path):
    (tmp_path / "r").mkdir()
    haupt = repo(tmp_path / "r")
    (haupt.repo / "vorlagen").mkdir(); (haupt.repo / "vorlagen/P.PRG").write_text("x")
    a, b = haupt.arbeiter(tmp_path / "w/1"), haupt.arbeiter(tmp_path / "w/2")
    assert a.repo != b.repo and (b.repo / "vorlagen/P.PRG").exists()
    t = next(x for x in haupt.tasks() if x.name == "F3")
    (a.repo / "src/F3.MOD").write_text("gut"); (b.repo / "src/F9.MOD").write_text("entwurf")
    commit = a.secure(t, "v1")
    assert (haupt.repo / "src/F3.MOD").read_text() == "gut" and (b.repo / "src/F9.MOD").exists()
    assert {x.name: x.status for x in haupt.tasks()}["F3"] is Status.MATCHED
    ast = subprocess.run(["git", "branch", "--contains", commit, "--format=%(refname:short)"], cwd=haupt.repo, capture_output=True, text=True).stdout
    assert "(" not in ast.splitlines()[0]                 # liegt auf dem Branch, nicht nur auf losgelöstem HEAD
    b.archive(Task("F9", "M1", "F9", 1), "v2")
    b._angleichen()
    assert (b.repo / "src/F3.MOD").read_text() == "gut" and not (b.repo / "src/F9.MOD").exists()
    assert haupt.arbeiter(tmp_path / "w/1").repo == a.repo  # vorhandener Worktree wird weiterbenutzt


def test_nur_genannte_aufgaben_reihum(tmp_path):
    """Gezielter Test: jede genannte Aufgabe einmal, erst danach Wiederholungen; andere bleiben liegen."""
    h = Zaehler(0)
    sup, _ = bau(tmp_path, 5, [Verdict.DIFFER, Verdict.MATCH], [LOCAL, HUMAN], h, arbeiter=1)
    assert sup.run(nur=["a:1", "a:3"]) == 4 and h.runs == ["a:1", "a:3", "a:1", "a:3"]
    with pytest.raises(SystemExit, match="a:9"):
        sup.run(nur=["a:9"])


def test_frueher_abbruch_nur_ohne_lebenszeichen(tmp_path):
    t = Tier("local", time_budget_s=20, max_attempts=1, fruehpruefung_s=1)
    s = run_bounded(["sh", "-c", "echo grübeln; sleep 15"], tmp_path, tmp_path / "a.log", t, lebt=lambda text: "make match" in text)
    assert s.ending is Ending.BUDGET and s.seconds < 10 and "kein Lebenszeichen" in (tmp_path / "a.log").read_text()
    s = run_bounded(["sh", "-c", "echo make match; sleep 3"], tmp_path, tmp_path / "b.log", t, lebt=lambda text: "make match" in text)
    assert s.ending is Ending.DONE and s.seconds >= 3


def test_lebenszeichen_und_auftragsdatei(tmp_path):
    a = repo(tmp_path); t = next(x for x in a.tasks() if x.name == "F3")
    assert not a.lebenszeichen(t, "$ ls src; cat Makefile") and a.lebenszeichen(t, "$ make match FN=F3") and a.lebenszeichen(t, "$ make tpc SRC=proben/P1.MOD")
    (tmp_path / "src/F3.MOD").write_text("x")
    assert a.lebenszeichen(t, "")
    (tmp_path / "re/IDIOMS.md").write_text("idiome")
    a._make = lambda *x: subprocess.CompletedProcess(x, 0, "PAKET", "")
    assert a.packet(t, []) == (tmp_path / "AUFTRAG.md").read_text() and "PAKET" in (tmp_path / "AUFTRAG.md").read_text()


def test_wartezeit_verlaengert_das_budget(tmp_path):
    """Gewartete Sekunden zählen nicht gegen das Zeitbudget, verlängern es aber höchstens auf das Doppelte."""
    t = Tier("local", time_budget_s=2, max_attempts=1)
    s = run_bounded(["sleep", "3"], tmp_path, tmp_path / "a.log", t, wartete=lambda: 1.8)
    assert s.ending is Ending.DONE and s.waited_s == 1.8
    s = run_bounded(["sleep", "20"], tmp_path, tmp_path / "b.log", t, wartete=lambda: 60.0)
    assert s.ending is Ending.BUDGET and 3.5 < s.seconds < 8
    s = run_bounded(["sleep", "20"], tmp_path, tmp_path / "c.log", t)
    assert s.ending is Ending.BUDGET and s.seconds < 3.5


def test_nachhaken_wenn_die_sitzung_im_denken_endet(tmp_path, monkeypatch):
    """Endet die Antwort nur mit Denken, geht es in derselben Sitzung weiter; sonst nicht."""
    from archaeologie.harness import opencode as oc
    from archaeologie.core.model import Task
    ruf = tmp_path / "ruf.txt"
    falsch = tmp_path / "opencode"
    falsch.write_text(f'#!/bin/sh\n[ "$1" = run ] && echo "$@" | tr "\\n" " " >> {ruf} && echo >> {ruf}\nexit 0\n')
    falsch.chmod(0o755)
    antworten = iter([True, False])
    monkeypatch.setattr(oc, "endete_im_denken", lambda c, sid: next(antworten))
    h = oc.OpenCode(model="m", workdir=tmp_path, log_dir=tmp_path / "log", command=str(falsch))
    s = h.run(Task(id="A", name="A", unit="M", size=1), "auftrag", Tier("local", time_budget_s=600, max_attempts=1))
    z = ruf.read_text().splitlines()
    assert s.ending is Ending.DONE and len(z) == 2 and "auftrag" in z[0] and "Write the complete draft" in z[1]
    assert z[0].split("--session ")[1].split()[0] == z[1].split("--session ")[1].split()[0]


def test_anstoss_ohne_entwurf(tmp_path, monkeypatch):
    """Ohne Entwurf nach `entwurf_s` wird angehalten und in derselben Sitzung zum Schreiben aufgefordert; mit Entwurf läuft sie weiter."""
    from archaeologie.harness import opencode as oc
    from archaeologie.core.model import Task
    ruf, datei, falsch = tmp_path / "ruf.txt", tmp_path / "entwurf", tmp_path / "opencode"
    falsch.write_text(f'#!/bin/sh\n[ "$1" = run ] || exit 0\necho "$@" >> {ruf}\ncase "$*" in *"Stop analysing"*) touch {datei}; sleep 3;; *) sleep 30;; esac\n')
    falsch.chmod(0o755)
    monkeypatch.setattr(oc, "endete_im_denken", lambda c, sid: False)
    monkeypatch.setattr(oc, "session_wait", lambda c, sid: 0.0)
    h = oc.OpenCode(model="m", workdir=tmp_path, log_dir=tmp_path / "log", command=str(falsch), entwurf=lambda t: datei.exists())
    s = h.run(Task(id="A", name="A", unit="M", size=1), "auftrag", Tier("local", time_budget_s=300, max_attempts=1, entwurf_s=2))
    z = ruf.read_text().splitlines()
    assert s.ending is Ending.DONE and not s.angehalten and len(z) == 2 and "Stop analysing" in z[1] and s.seconds < 15
    assert z[0].split("--session ")[1].split()[0] == z[1].split("--session ")[1].split()[0]


def test_sitzung_endet_auch_im_dienst(tmp_path):
    """Vor dem Start werden Reste im selben Arbeitsordner beendet, danach die eigene Sitzung; fremde bleiben unberührt."""
    from archaeologie.harness import opencode as oc
    from archaeologie.core.model import Task
    ruf, falsch, aktiv = tmp_path / "ruf.txt", tmp_path / "opencode", tmp_path / "aktiv.json"
    aktiv.write_text('{"data":{"ses_archalt":{"type":"running"},"ses_archfremd":{"type":"running"},"ses_nutzer":{"type":"running"}}}')
    falsch.write_text(f"""#!/usr/bin/env python3
import json, pathlib, re, sys
a = pathlib.Path({str(aktiv)!r}); z = " ".join(sys.argv[1:]); d = json.loads(a.read_text())
if sys.argv[1] == "run":
    d["data"][re.search(r"--session (\\S+)", z)[1]] = {{"type": "running"}}; a.write_text(json.dumps(d))
elif z.endswith("/active"): print(a.read_text())
elif "interrupt" in z:
    i = z.split("/")[3]; open({str(ruf)!r}, "a").write(i + chr(10)); d["data"].pop(i, None); a.write_text(json.dumps(d)); print("{{}}")
elif z.endswith("/message"): print('{{"data": []}}')
else: print(json.dumps({{"data": {{"location": {{"directory": {str(tmp_path)!r} if "archalt" in z else "/woanders"}}}}}}))
""")
    falsch.chmod(0o755)
    h = oc.OpenCode(model="m", workdir=tmp_path, log_dir=tmp_path / "log", command=str(falsch))
    h.run(Task(id="A", name="A", unit="M", size=1), "auftrag", Tier("local", time_budget_s=60, max_attempts=1))
    z = ruf.read_text().split()
    assert z[0] == "ses_archalt" and len(z) == 2 and z[1].startswith("ses_arch") and "ses_archfremd" in aktiv.read_text() and "ses_nutzer" in aktiv.read_text()
