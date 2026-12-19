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
    at.text_input(key="approver").input("M. Keller").run()
    at.button(key="btn_approve").click().run()
    assert any("Übertragen" in s.value for s in at.success)
    assert (tmp_path / "outbox" / "T-2026-1007.json").exists()


def test_missing_approver_blocks(tmp_path):
    at = _start(0)
    at.button(key="btn_approve").click().run()
    assert any("blockiert" in e.value for e in at.error)
    assert not (tmp_path / "outbox").exists()


def test_custom_input_with_bad_json():
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.radio(key="mode").set_value("Eigene Eingabe").run()
    at.text_area(key="note_custom").input("drucker getestet").run()
    at.text_area(key="ticket_custom").input("{kaputt").run()
    at.button(key="btn_run").click().run()
    assert any("Ticket-JSON ungültig" in e.value for e in at.error)
