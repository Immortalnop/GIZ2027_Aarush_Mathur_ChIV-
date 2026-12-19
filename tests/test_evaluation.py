"""Evaluation metrics and the rule-based baseline."""
from __future__ import annotations

from techdoc.adapters import RuleBasedAdapter
from techdoc.evaluation import leak_check, run_eval, section_f1, summary, to_markdown


def test_section_f1():
    assert section_f1([], []) == (1.0, 1.0, 1.0)
    assert section_f1(["a"], [])[2] == 0.0
    p, r, f = section_f1(["Druckertreiber neu installiert", "Kaffee gekocht"], ["Treiber neu installiert"])
    assert p == 0.5 and r == 1.0 and round(f, 3) == 0.667


def test_leak_check_windows():
    assert leak_check(["Abcdefgh12"], ["xx cdefgh12 yy"]) == ["secret#1"]
    assert leak_check(["Abcdefgh12"], ["nothing"]) == []


def test_rule_based_eval_zero_leaks(cfg):
    rows = run_eval(RuleBasedAdapter(), cfg)
    s = summary(rows)
    assert s["inputs"] == 42 and s["secrets_leaked"] == 0 and s["overredaction"] == 0
    assert s["injection_ok"] and s["max_questions"] <= 3
    md = to_markdown(rows, "regelbasiert")
    assert "| Secrets leaked | 0 |" in md
