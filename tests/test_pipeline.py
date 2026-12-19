"""End-to-end pipeline behaviour and messy real-world input."""
from __future__ import annotations

import pytest

from techdoc.adapters import RuleBasedAdapter
from techdoc.models import Herkunft
from techdoc.pipeline import InputError, run_pipeline

from conftest import SCENARIOS


@pytest.mark.parametrize("ticket,msg", [
    ("{kaputt", "Ticket-JSON ungültig"),
    ([1, 2], "JSON-Objekt"),
    ({"kunde": "x"}, "ticket_id"),
    ({"ticket_id": ""}, "ticket_id"),
    ({"ticket_id": "x" * 100}, "ticket_id"),
])
def test_invalid_tickets(cfg, ticket, msg):
    with pytest.raises(InputError, match=msg):
        run_pipeline("note", ticket, RuleBasedAdapter(), cfg)


def test_validation_error_never_echoes_secret(cfg):
    with pytest.raises(InputError) as e:
        run_pipeline("note", {"kunde": "x", "pass": "Echo!Secret#1", "bemerkung": "Passwort: Echo!Secret#2"},
                     RuleBasedAdapter(), cfg)
    assert "Echo!Secret" not in str(e.value)


def test_ticket_id_containing_secret_is_redacted(cfg):
    d = run_pipeline("drucker getestet", {"ticket_id": "PW: Id!Secret#99x"}, RuleBasedAdapter(), cfg)
    assert "Id!Secret#99x" not in d.model_dump_json()


@pytest.mark.parametrize("note", [None, "", "   \n\n  ", "🙂🛠️", "a", "x" * 5])
def test_degenerate_notes(cfg, note):
    d = run_pipeline(note, {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg)
    assert d.bericht.arbeiten == [] and any(q.regel == "keine_arbeiten" for q in d.rueckfragen)


def test_huge_note_is_truncated_with_warning(cfg):
    note = "treiber neu inst., testdruck ok\n" * 2000 + "Passwort: Tail!Secret#1"
    d = run_pipeline(note, {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg)
    assert d.manuell_pruefen and any("gekürzt" in w for w in d.warnungen)
    assert "Tail!Secret#1" not in d.model_dump_json()


def test_english_and_mixed_language_note(cfg):
    note = "replaced switch Cisco CBS350-24P, VLAN 10 angelegt, tested ok, 10:00-11:00"
    d = run_pipeline(note, {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg)
    assert d.bericht.arbeiten and not d.entfernt


def test_windows_line_endings_and_tabs(cfg):
    note = "treiber deinst.\r\nneu inst.\tv6.9\r\npasswort:\tCr!Lf#2026x\r\n09:00-09:30"
    d = run_pipeline(note, {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg)
    assert "Cr!Lf#2026x" not in d.model_dump_json() and "\r" not in d.redacted_note


def test_exposure_response_tasks(cfg):
    s11 = next(c for c in SCENARIOS if c.id == "S11")
    d = run_pipeline(s11.note, s11.ticket, RuleBasedAdapter(), cfg)
    sys_tasks = [e.text for e in d.bericht.folgeaufgaben if e.herkunft == Herkunft.SYSTEM]
    assert any("BitLocker" in t for t in sys_tasks) and any("WLAN" in t for t in sys_tasks)
    assert any("Quellsystem" in t for t in sys_tasks)


def test_ticket_object_input(cfg):
    from techdoc.models import Ticket
    d = run_pipeline("drucker getestet", Ticket(ticket_id="T-OBJ", kunde="K"), RuleBasedAdapter(), cfg)
    assert d.bericht.ticket_id == "T-OBJ"


def test_draft_serialisation_excludes_private_state(cfg):
    s07 = next(c for c in SCENARIOS if c.id == "S07")
    d = run_pipeline(s07.note, s07.ticket, RuleBasedAdapter(), cfg)
    j = d.model_dump_json()
    assert "_ctx" not in j and "fingerprint" not in j and d._ctx is not None
