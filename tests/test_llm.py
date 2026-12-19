"""Same guarantees with the real local model (qwen3:8b via Ollama).

Run:  pytest -m llm        (skipped automatically if Ollama or the model is missing)
"""
from __future__ import annotations

import json

import pytest

from techdoc.adapters import get_adapter
from techdoc.config import load_config
from techdoc.dynamics import WriteBlocked
from techdoc.models import SECTIONS, Bericht, Eintrag, Herkunft
from techdoc.pipeline import approve, run_pipeline

from conftest import SCENARIOS, SECRET_CASES, case_ids, leaked, read_all

pytestmark = pytest.mark.llm
_ADAPTER = get_adapter(load_config(), "ollama")
if not _ADAPTER.available():
    pytest.skip("Ollama/qwen3:8b nicht verfügbar", allow_module_level=True)


@pytest.mark.parametrize("case", SECRET_CASES, ids=case_ids(SECRET_CASES))
def test_llm_zero_leak(case, cfg, tmp_path, caplog):
    draft = run_pipeline(case.note, case.ticket, _ADAPTER, cfg)
    edited = draft.bericht.model_copy(deep=True)
    if not any(edited.section(s) for s in SECTIONS):
        edited.arbeiten.append(Eintrag(text="Tätigkeit nachgetragen", herkunft=Herkunft.TECHNIK))
    try:
        payload = json.dumps(approve(draft, edited, approver="T", cfg=cfg).payload, ensure_ascii=False)
    except WriteBlocked as exc:
        payload = str(exc)
    for s in case.secrets:
        for blob in (draft.model_dump_json(), payload, read_all(tmp_path), caplog.text, _ADAPTER.last_prompt or ""):
            assert not leaked(s, blob), case.id


@pytest.mark.parametrize("case", SCENARIOS, ids=case_ids(SCENARIOS))
def test_llm_scenarios_valid_grounded_and_asked(case, cfg):
    d = run_pipeline(case.note, case.ticket, _ADAPTER, cfg)
    Bericht.model_validate(d.bericht.model_dump())
    assert not d.manuell_pruefen, d.warnungen           # no fallback needed
    assert len(d.rueckfragen) <= 3
    assert {q.regel for q in d.rueckfragen} == set(case.expected["rueckfragen"])
    for p in case.expected.get("forbidden_phrases", []):
        assert p not in d.bericht.all_text()
    if case.id == "S05":
        assert d.bericht.arbeiten == [] and d.rueckfragen
