"""Adapter st_modula2: Urteil, Aufgabenliste, Sichern und Zurücksetzen (ohne Compiler)."""
import json
import subprocess

from archaeologie.adapters.st_modula2 import StModula2, parse_match
from archaeologie.core.model import Status, Verdict


def test_urteil():
    assert parse_match("MATCH F01 42 Bytes\nergebnis F01: MATCH\n", "F01").verdict is Verdict.MATCH
    assert parse_match("Übersetzungsfehler …\nergebnis F01: DIFFER\nmake: *** Error 1\n", "F01").verdict is Verdict.DIFFER
    assert parse_match("ergebnis F012: MATCH\n", "F01").verdict is Verdict.ERROR
    assert parse_match("Traceback (most recent call last):\n", "F01").verdict is Verdict.ERROR


def repo(tmp_path):
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True)
    k = [dict(name="F1", adr=1, groesse=40, art="spiel", modul="M1"), dict(name="F2", adr=2, groesse=50, art="spiel", modul="M1", aussen="F3"),
         dict(name="F3", adr=3, groesse=60, art="spiel", modul="M1"), dict(name="F4", adr=4, groesse=900, art="spiel", modul="M1"),
         dict(name="GEMX.1", adr=0, groesse=8, art="bib", modul="GEMX")]
    for d in ("re", "src", "proben"):
        (tmp_path / d).mkdir()
    (tmp_path / "re/karte.json").write_text(json.dumps(k))
    (tmp_path / "src/F1.MOD").write_text("MODULE F1;\n")
    (tmp_path / "proben/P.MOD").write_text("x\n")
    g("init", "-q"); g("config", "user.name", "t"); g("config", "user.email", "t@t"); g("add", "-A"); g("commit", "-qm", "x")
    return StModula2(repo=tmp_path, run_dir=tmp_path.parent / (tmp_path.name + "-laeufe"), max_bytes=500)


def test_aufgaben(tmp_path):
    t = {x.name: x for x in repo(tmp_path).tasks()}
    assert set(t) == {"F1", "F3"}                        # innere gehört zu F3, F4 ist zu groß, Bibliothek fehlt
    assert t["F1"].status is Status.MATCHED and t["F3"].status is Status.OPEN and t["F3"].size == 110


def test_archiv_stellt_alles_wieder_her(tmp_path):
    a = repo(tmp_path); t = next(x for x in a.tasks() if x.name == "F3")
    (tmp_path / "src/F3.MOD").write_text("entwurf"); (tmp_path / "src/F1.MOD").write_text("kaputt")
    a.archive(t, "v1")
    assert not (tmp_path / "src/F3.MOD").exists() and (tmp_path / "src/F1.MOD").read_text() == "MODULE F1;\n"
    assert a._entwurf(t) == "entwurf"


def test_sichern_nur_die_aufgabe(tmp_path):
    a = repo(tmp_path); t = next(x for x in a.tasks() if x.name == "F3")
    (tmp_path / "src/F3.MOD").write_text("gut"); (tmp_path / "src/F1.MOD").write_text("kaputt"); (tmp_path / "proben/Q.MOD").write_text("q")
    a.secure(t, "v1")
    assert {x.name: x.status for x in a.tasks()}["F3"] is Status.MATCHED
    assert (tmp_path / "src/F1.MOD").read_text() == "MODULE F1;\n" and not (tmp_path / "proben/Q.MOD").exists()


def test_modul_als_aufgabe(tmp_path):
    """Modul zusammensetzen: zwei Ergebnisdateien; nach einem Fehlversuch geht es mit dem letzten Stand weiter."""
    a = repo(tmp_path); (tmp_path / "module").mkdir(); (tmp_path / "module/M1.DEF").write_text("alt\n")
    (tmp_path / "Makefile").write_text("entwurf:\n\t@echo roh > module/M1.ROH; echo 'PROCEDURE F1;'\n")
    g = lambda *x: subprocess.run(["git", *x], cwd=tmp_path, check=True, capture_output=True)
    g("add", "-A"); g("commit", "-qm", "y"); a.module = ("M1",)
    t = next(x for x in a.tasks() if x.name == "M1")
    assert t.status is Status.OPEN and t.size == 1050
    assert "PROCEDURE F1;" in a.packet(t, []) and (tmp_path / "module/M1.MOD").read_text() == "roh\n" and not (tmp_path / "module/M1.ROH").exists()
    (tmp_path / "module/M1.MOD").write_text("halb"); (tmp_path / "module/M1.DEF").write_text("neu")
    a.archive(t, "20260101-000000-M1-local")
    assert not (tmp_path / "module/M1.MOD").exists() and (tmp_path / "module/M1.DEF").read_text() == "alt\n"
    a.packet(t, ["DIFF"])
    assert (tmp_path / "module/M1.MOD").read_text() == "halb" and (tmp_path / "module/M1.DEF").read_text() == "neu"
    a.secure(t, "v2")
    assert next(x for x in a.tasks() if x.name == "M1").status is Status.MATCHED and (tmp_path / "module/M1.DEF").read_text() == "neu"
