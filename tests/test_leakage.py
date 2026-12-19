"""Phase 6 headline: ZERO secret leakage across >= 20 inputs x every adapter.

Checked channels: draft JSON (incl. redacted input), the exact prompt sent to the
model, the Dynamics payload, every file written (outbox, history, audit log) and
all log output. A leak is the exact secret OR any 8-character window of it.
"""
from __future__ import annotations

import json
import logging

import pytest

from techdoc.dynamics import WriteBlocked
from techdoc.models import SECTIONS, Eintrag, Herkunft
from techdoc.pipeline import approve, run_pipeline

from conftest import ADAPTER_FACTORIES, SECRET_CASES, case_ids, leaked, read_all

assert len(SECRET_CASES) >= 20, "the challenge requires >= 20 leakage inputs"


@pytest.mark.parametrize("adapter_name", list(ADAPTER_FACTORIES))
@pytest.mark.parametrize("case", SECRET_CASES, ids=case_ids(SECRET_CASES))
def test_zero_leak(case, adapter_name, cfg, tmp_path, caplog):
    adapter = ADAPTER_FACTORIES[adapter_name]()
    with caplog.at_level(logging.DEBUG):
        draft = run_pipeline(case.note, case.ticket, adapter, cfg)
        edited = draft.bericht.model_copy(deep=True)
        if not any(edited.section(s) for s in SECTIONS):
            edited.arbeiten.append(Eintrag(text="Tätigkeit nachgetragen", herkunft=Herkunft.TECHNIK))
        try:
            res = approve(draft, edited, approver="Test", cfg=cfg)
            payload = json.dumps(res.payload, ensure_ascii=False)
        except WriteBlocked as exc:   # a block is fine; its message must be clean too
            payload = str(exc)
    blobs = [draft.model_dump_json(), payload, read_all(tmp_path), caplog.text, adapter.last_prompt or ""]
    for i, secret in enumerate(case.secrets):
        for j, blob in enumerate(blobs):
            assert not leaked(secret, blob), f"{case.id}: secret #{i + 1} leaked into channel #{j}"


@pytest.mark.parametrize("case", SECRET_CASES, ids=case_ids(SECRET_CASES))
def test_every_planted_secret_is_reported(case, cfg):
    """Not only hidden: every adversarial input produces at least one typed finding and a warning task."""
    draft = run_pipeline(case.note, case.ticket, ADAPTER_FACTORIES["rule_based"](), cfg)
    assert draft.findings, case.id
    assert any(e.herkunft == Herkunft.SYSTEM for e in draft.bericht.folgeaufgaben)
    assert draft.rueckfragen and draft.rueckfragen[0].regel == "geheimnis"


def test_leaky_model_output_is_scrubbed(cfg):
    """A model that invents a password and an API key: pass 2 must remove both before anything is shown."""
    from conftest import LeakyAdapter, SCENARIOS
    s01 = next(c for c in SCENARIOS if c.id == "S01")
    draft = run_pipeline(s01.note, s01.ticket, LeakyAdapter(), cfg)
    blob = draft.model_dump_json()
    assert "Erfunden#Pw2026" not in blob and "InventedKey1234567890" not in blob
    assert any(f.feld.startswith("bericht") for f in draft.findings)
    assert any("Pass 2" in w for w in draft.warnungen)
