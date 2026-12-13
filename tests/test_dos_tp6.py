"""Prüfer-Auswertung des Adapters dos_tp6 (Ausgabeformat von `make match`, aus echten Bench-Logs)."""
from archaeologie.adapters.dos_tp6 import parse_match
from archaeologie.core.model import Verdict

UNIT_OK = """MATCH   CureWounds       ovl04:0401    247 bytes code,  59 pool, 21 address fields
stub    RaiseDead        ovl04:0510
match ovl04: 1 matched, 0 nested, 0 differ, 10 stubs
"""
UNIT_OTHER_BROKEN = """MATCH   CureWounds       ovl04:0401    247 bytes code,  59 pool, 21 address fields
DIFF    AskCastAnyway    ovl04:0013   first difference at +0x12
match ovl04: 1 matched, 0 nested, 1 differ, 9 stubs
"""
UNIT_DIFF = """DIFF    CureWounds       ovl04:0401   length 251 vs 247
match ovl04: 0 matched, 0 nested, 1 differ, 10 stubs
"""
COMPILE_ERROR = "OVL04.PAS(412): Error 85: \";\" expected.\nmake: *** [Makefile:90: match] Error 1\n"
TOOL_CRASH = "Traceback (most recent call last):\n  File \"tools/match/match.py\", line 1\nKeyError: 'x'\n"


def test_match_only_if_unit_clean():
    assert parse_match(UNIT_OK, "CureWounds", 0).verdict is Verdict.MATCH
    assert parse_match(UNIT_OTHER_BROKEN, "CureWounds", 1).verdict is Verdict.DIFFER


def test_diff_and_stub():
    assert parse_match(UNIT_DIFF, "CureWounds", 1).verdict is Verdict.DIFFER
    assert parse_match(UNIT_OK, "RaiseDead", 0).verdict is Verdict.DIFFER


def test_compile_error_is_model_and_crash_is_tool():
    assert parse_match(COMPILE_ERROR, "CureWounds", 2).verdict is Verdict.DIFFER
    assert parse_match(TOOL_CRASH, "CureWounds", 1).verdict is Verdict.ERROR


def test_name_prefix_not_confused():
    out = "MATCH   CureWoundsX      ovl04:0999    10 bytes code\nmatch ovl04: 1 matched, 0 nested, 0 differ, 0 stubs\n"
    assert parse_match(out, "CureWounds", 0).verdict is Verdict.DIFFER
