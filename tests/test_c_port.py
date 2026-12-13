"""Adapter c_port: nur erlaubte Dateien zählen, Treffer landen im Hauptordner, Entwürfe werden weitergereicht."""
import subprocess

import pytest

from archaeologie.adapters.c_port import CPort
from archaeologie.core.model import Verdict


@pytest.fixture
def haupt(tmp_path):
    r = tmp_path / "repo"
    (r / "aufgaben").mkdir(parents=True)
    (r / "aufgaben/eins.toml").write_text('dateien = ["a.txt"]\nzeilen = 5\n')
    (r / "aufgaben/eins.md").write_text("Write gut into a.txt.\n")
    (r / "a.txt").write_text("leer\n")
    (r / "soll.txt").write_text("gut\n")
    (r / ".gitignore").write_text("AUFTRAG.md\n")
    (r / "Makefile").write_text("clean:\n\t@true\npruefe:\n\t@cmp -s a.txt soll.txt && echo 'ergebnis $(A): MATCH' || echo 'ergebnis $(A): DIFFER'\n")
    for c in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", *c], cwd=r, check=True)
    return CPort(repo=r, run_dir=tmp_path / "entwuerfe")


def test_treffer_geht_in_den_hauptordner(haupt, tmp_path):
    w = haupt.arbeiter(tmp_path / "w1")
    t = w.tasks()[0]
    assert "Write gut" in w.packet(t, []) and not w.entwurf_da(t)
    (w.repo / "a.txt").write_text("gut\n")
    assert w.entwurf_da(t) and w.verify(t).verdict is Verdict.MATCH
    assert w.secure(t, "v1")
    assert (haupt.repo / "a.txt").read_text() == "gut\n"
    assert subprocess.run(["git", "status", "--short"], cwd=haupt.repo, capture_output=True, text=True).stdout == ""


def test_aenderungen_am_pruefer_werden_zurueckgenommen(haupt, tmp_path):
    w = haupt.arbeiter(tmp_path / "w1")
    t = w.tasks()[0]
    w.packet(t, [])
    (w.repo / "soll.txt").write_text("leer\n")
    (w.repo / "neu.txt").write_text("x")
    c = w.verify(t)
    assert c.verdict is Verdict.DIFFER and set(c.extra["fremd"]) == {"soll.txt", "neu.txt"}
    assert not (w.repo / "neu.txt").exists()


def test_entwurf_wird_fortgesetzt(haupt, tmp_path):
    w = haupt.arbeiter(tmp_path / "w1")
    t = w.tasks()[0]
    w.packet(t, [])
    (w.repo / "a.txt").write_text("halb\n")
    w.archive(t, "20260101-000000-eins-local")
    assert (w.repo / "a.txt").read_text() == "leer\n"
    assert "DIFFER" in w.packet(t, ["ergebnis eins: DIFFER"])
    assert (w.repo / "a.txt").read_text() == "halb\n"


def test_kaputter_ausgangsstand_faellt_vor_der_sitzung_auf(haupt, tmp_path):
    (haupt.repo / "Makefile").write_text((haupt.repo / "Makefile").read_text() + "vorpruefung:\n\t@cat fehlt.h\n")
    subprocess.run(["git", "commit", "-qam", "y"], cwd=haupt.repo, check=True)
    w = haupt.arbeiter(tmp_path / "w1")
    with pytest.raises(RuntimeError, match="Ausgangsstand baut nicht"):
        w.packet(w.tasks()[0], [])
