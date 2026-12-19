"""Schema validation of model output, report and Dynamics payload."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from techdoc.adapters import RuleBasedAdapter
from techdoc.dynamics import REQUIRED_KEYS, build_payload, validate_payload
from techdoc.extract import ModelOutput
from techdoc.models import Bericht, Ticket
from techdoc.pipeline import run_pipeline

from conftest import SCENARIOS, case_ids


@pytest.mark.parametrize("case", SCENARIOS, ids=case_ids(SCENARIOS))
def test_output_validates_and_payload_complete(case, cfg):
    d = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
    Bericht.model_validate(d.bericht.model_dump())
    assert d.bericht.ticket_id == case.ticket["ticket_id"] and d.bericht.kunde == case.ticket["kunde"]
    p = build_payload(d.bericht, approver="T", adapter="x", redaction_count=0, edit_rate=0)
    assert validate_payload(p) == [] and all(k in p for k in REQUIRED_KEYS)
    assert len(p["tasks"]) == len(d.bericht.folgeaufgaben)


@pytest.mark.parametrize("raw,expected_len", [
    ({"arbeiten": ["Treiber installiert"], "aenderungen": None, "folgeaufgaben": {"text": "x", "quelle": "y"}}, 1),
    ({"arbeiten": [{"text": "a", "quelle": None}]}, 1),
    ({}, 0),
])
def test_model_output_coercion(raw, expected_len):
    m = ModelOutput.model_validate(raw)
    assert len(m.arbeiten) == expected_len


@pytest.mark.parametrize("raw", [{"arbeiten": 5}, {"arbeiten": [{"quelle": "ohne text"}]}, {"arbeiten": [[1, 2]]}])
def test_model_output_rejects_garbage(raw):
    with pytest.raises(ValidationError):
        ModelOutput.model_validate(raw)


def test_validate_payload_errors():
    assert validate_payload([]) == ["Payload ist kein JSON-Objekt"]
    errs = validate_payload({"msdyn_name": " ", "techdoc_bericht": {"arbeiten": "kein array"}})
    assert any("leer" in e for e in errs) and any("Liste" in e for e in errs) and any("Pflichtfeld" in e for e in errs)


def test_ticket_coercion_and_extra_fields():
    t = Ticket.model_validate({"ticket_id": 4711, "kunde": None, "custom": {"x": 1}})
    assert t.ticket_id == "4711" and t.kunde == "" and t.model_extra == {"custom": {"x": 1}}
    with pytest.raises(ValidationError):
        Ticket.model_validate({"kunde": "ohne id"})


def test_project_root_resolution(tmp_path, monkeypatch):
    """TECHDOC_HOME wins (Docker sets /app); otherwise the source checkout is used."""
    import techdoc.config as config
    monkeypatch.setenv("TECHDOC_HOME", str(tmp_path))
    assert config._find_root() == tmp_path.resolve()
    monkeypatch.delenv("TECHDOC_HOME")
    assert (config._find_root() / "config.yaml").exists()
