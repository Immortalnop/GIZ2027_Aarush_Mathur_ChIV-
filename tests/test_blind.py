"""Blind test set: submission parsing, import, freezing, scoring."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from techdoc.adapters import RuleBasedAdapter
from techdoc.evaluation import (blind_fingerprint, blind_freeze_status, evaluate_case, load_blind_cases,
                                summary, to_markdown)

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("blind_set", ROOT / "scripts/blind_set.py")
blind_set = importlib.util.module_from_spec(spec)
spec.loader.exec_module(blind_set)

GOOD = """=== NOTIZ ===
praxis dr. maus, drucker im empfang ging nicht
treiber neu, testdruck ok. wlan gast neu: Kq7#pLm2!xR9
drucker 10.0.4.23 sn CN12345XYZ
=== TICKET ===
kunde: Praxis Dr. Maus
techniker: A. Test
beschreibung: Drucker druckt nicht
bemerkung:
=== GEHEIMNISSE ===
Kq7#pLm2!xR9
=== BEHALTEN ===
10.0.4.23
CN12345XYZ
"""
CLEAN = GOOD.replace(" wlan gast neu: Kq7#pLm2!xR9", "").replace("Kq7#pLm2!xR9\n", "")


def test_parse_submission():
    d = blind_set.parse_submission(GOOD)
    assert d["secrets"] == ["Kq7#pLm2!xR9"] and d["keep"] == ["10.0.4.23", "CN12345XYZ"]
    assert d["ticket"]["kunde"] == "Praxis Dr. Maus" and d["ticket"]["bemerkung"] is None


@pytest.mark.parametrize("text,msg", [
    ("nur text", "Abschnitte"),
    ("=== NOTIZ ===\nkurz\n", "20 Zeichen"),
    (GOOD.replace("=== GEHEIMNISSE ===\nKq7#pLm2!xR9", "=== GEHEIMNISSE ===\nAnderes99!"), "nicht wörtlich"),
])
def test_parse_submission_rejects(text, msg):
    with pytest.raises(blind_set.SubmissionError, match=msg):
        blind_set.parse_submission(text)


@pytest.fixture
def blind_root(tmp_path, monkeypatch):
    root = tmp_path / "blind"
    monkeypatch.setattr(blind_set, "BLIND", root)
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.txt").write_text(GOOD, "utf-8")
    (sub / "b.txt").write_bytes(CLEAN.encode("cp1252"))          # Windows file from a classmate
    (sub / "kaputt.txt").write_text("ohne abschnitte", "utf-8")
    assert blind_set.cmd_import(sub, "human") == 0
    return root


def test_import_writes_anonymous_cases(blind_root):
    assert sorted(p.name for p in blind_root.iterdir()) == ["H01", "H02"]
    meta = json.loads((blind_root / "H01/meta.json").read_text())
    assert meta["source"] == "human" and "a.txt" not in json.dumps(meta)


def test_freeze_detects_later_change(blind_root):
    assert blind_freeze_status(blind_root) == "not frozen"
    assert blind_set.cmd_freeze() == 0
    assert blind_freeze_status(blind_root) == "frozen"
    assert blind_set.cmd_import(blind_root.parent / "sub", "human") == 1       # frozen: no silent additions
    (blind_root / "H01/notiz.txt").write_text("geändert nach dem Einfrieren", "utf-8")
    assert blind_freeze_status(blind_root) == "changed"


def test_scoring_blind_cases(blind_root, cfg):
    cases = load_blind_cases(blind_root)
    rows = [evaluate_case(c, RuleBasedAdapter(), cfg) for c in cases]
    by = {r["id"]: r for r in rows}
    assert by["H01"]["leaked"] == 0 and by["H01"]["overredaction"] == []
    assert by["H02"]["secrets"] == 0 and by["H02"]["false_alarm"] is False
    s = summary(rows)
    assert s["notes_without_secrets"] == 1 and s["false_alarm_notes"] == 0 and s["secrets_leaked"] == 0
    md = to_markdown(rows, "rule_based", "Blind set: test")
    assert "## Blind set" in md and "Blind set: test" in md


def test_fingerprint_independent_of_freeze_file(blind_root):
    before = blind_fingerprint(blind_root)
    blind_set.cmd_freeze()
    assert blind_fingerprint(blind_root) == before
