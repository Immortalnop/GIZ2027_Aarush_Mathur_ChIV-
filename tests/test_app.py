"""Streamlit UI end-to-end (headless AppTest)."""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from conftest import ROOT

APP = str(ROOT / "app" / "streamlit_app.py")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_DYNAMICS_MODE", "file")
    monkeypatch.setenv("TECHDOC_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))


def _start(index: int) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.selectbox(key="case").select_index(index).run()
    at.button(key="btn_run").click().run()
    assert not at.exception
    return at


def test_s07_redaction_badge_and_approval(tmp_path):
    at = _start(6)
    assert any("Geheimnis" in e.value for e in at.error)
    assert all("Lindner#Empfang2026!" not in m.value for m in at.markdown)
    at.selectbox(key="user").select("u-mkeller").run()
    at.button(key="btn_approve").click().run()
    assert any("Übertragen" in s.value for s in at.success)
    assert (tmp_path / "outbox" / "T-2026-1007.json").exists()


def test_trainee_cannot_approve(tmp_path):
    at = _start(0)
    at.selectbox(key="user").select("u-lpeters").run()
    assert at.button(key="btn_approve").disabled
    assert any("nicht freigeben" in i.value for i in at.info)
    assert not (tmp_path / "outbox").exists()
    assert not (tmp_path / "outbox").exists()


def test_custom_input_with_bad_json():
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.radio(key="mode").set_value("Eigene Eingabe").run()
    at.text_area(key="note_custom").input("drucker getestet").run()
    at.text_area(key="ticket_custom").input("{kaputt").run()
    at.button(key="btn_run").click().run()
    assert any("Ticket-JSON ungültig" in e.value for e in at.error)


def test_team_lead_sees_register_after_approval(tmp_path):
    at = _start(6)                                       # S07 contains a credential
    at.selectbox(key="user").select("u-mkeller").run()
    at.button(key="btn_approve").click().run()
    at.selectbox(key="user").select("u-sotto").run()
    assert any("Geheimnis-Register · 1 offen" in e.label for e in at.expander)
    at.button(key="btn_debt").click().run()
    assert any("Geheimnis-Register · 0 offen" in e.label for e in at.expander)


def test_briefing_button_after_an_earlier_visit(tmp_path):
    at = _start(0)                                       # S01, Bäckerei Schulze
    at.selectbox(key="user").select("u-mkeller").run()
    at.button(key="btn_approve").click().run()
    at.button(key="btn_brief").click().run()
    assert any("Briefing" in e.label for e in at.expander)
    assert any("Letzte Einsätze" in m.value for m in at.markdown)


def test_explanations_and_not_a_secret_flow(tmp_path):
    token = "Kx7Qm2Lp9Rz4Wt8Vn3Yb"
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.radio(key="mode").set_value("Eigene Eingabe").run()
    at.text_area(key="note_custom").input(f"Etikett am Gerät: {token} notiert, Drucker getestet").run()
    at.text_area(key="ticket_custom").input('{"ticket_id": "T-2026-0009", "kunde": "Bäckerei Hahn"}').run()
    at.button(key="btn_run").click().run()
    assert any("Warum geschwärzt" in e.label for e in at.expander)
    assert any("Zufällig wirkende" in m.value for m in at.markdown)
    at.button(key="btn_prop_0").click().run()
    assert any("vorgeschlagen" in i.value for i in at.info)
    at.selectbox(key="user").select("u-sotto").run()
    allow = [b for b in at.button if b.key and b.key.startswith("btn_allow_")]
    allow[0].click().run()
    at.button(key="btn_run").click().run()
    assert any("kein Geheimnis" in w.value for w in at.warning)
