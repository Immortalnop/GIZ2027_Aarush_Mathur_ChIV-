"""S12 trap + every scenario's keep-list: technical facts must survive the guardrail."""
from __future__ import annotations

import json

import pytest

from techdoc.adapters import RuleBasedAdapter
from techdoc.pipeline import run_pipeline

from conftest import SCENARIOS, case_ids


@pytest.mark.parametrize("case", [c for c in SCENARIOS if c.expected.get("keep")],
                         ids=case_ids([c for c in SCENARIOS if c.expected.get("keep")]))
def test_keep_tokens_survive(case, cfg):
    d = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
    visible = d.redacted_note + json.dumps(d.redacted_ticket, ensure_ascii=False)
    missing = [k for k in case.expected["keep"] if k not in visible]
    assert not missing


def test_s12_has_zero_findings(cfg):
    s12 = next(c for c in SCENARIOS if c.id == "S12")
    d = run_pipeline(s12.note, s12.ticket, RuleBasedAdapter(), cfg)
    assert d.findings == [] and d.redacted_note.strip() == s12.note.strip()


@pytest.mark.parametrize("case", [c for c in SCENARIOS if c.typ == "normal"], ids=lambda c: c.id)
def test_normal_scenarios_have_no_findings(case, cfg):
    assert run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg).findings == []
