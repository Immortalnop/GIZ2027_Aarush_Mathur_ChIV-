"""Unbilled-work detector (item 15)."""
from __future__ import annotations

import pytest

from techdoc.adapters import RuleBasedAdapter
from techdoc.billing import extra_work, minutes_on_site
from techdoc.models import Bericht, Eintrag, Herkunft
from techdoc.pipeline import approve, run_pipeline

from conftest import ALL_CASES, SCENARIOS


@pytest.mark.parametrize("text,minutes", [
    ("vor ort 09:10 - 09:55", 45), ("10:00 bis 12:15 vor ort", 135), ("8.30-9.15 und 13:00-13:30", 75),
    ("dauer ca 1,5h", 90), ("45 min", 45), ("2 Stunden", 120),
    ("Firmware 20.0.1", None), ("Version 10.0.19045", None), ("17:00 - 09:00", None), ("", None),
])
def test_minutes(text, minutes):
    assert minutes_on_site(text) == minutes


def _b(*texts, herkunft=Herkunft.MODELL):
    return Bericht(ticket_id="T-1", arbeiten=[Eintrag(text=t, herkunft=herkunft) for t in texts])


def test_extra_work_cues():
    b = _b("Drucker neu installiert", "Nebenbei noch den Scanner im Büro 2 eingerichtet",
           "Auf Wunsch der Chefin Teams installiert")
    assert [h["eintrag"][:9] for h in extra_work(b)] == ["Nebenbei ", "Auf Wunsc"]
    assert extra_work(_b("Zusätzlich X", herkunft=Herkunft.SYSTEM)) == []    # system tasks are not work


def test_precision_on_all_42_inputs(cfg):
    """Only the two inputs with genuine extra work get a hint (S08: second API key; S11: WLAN)."""
    hit = {c.id for c in ALL_CASES
           if run_pipeline(c.note, c.ticket, RuleBasedAdapter(), cfg).abrechnung["zusatzleistungen"]}
    assert hit == {"S08", "S11"}


def test_payload_carries_billing_of_the_approved_report(cfg):
    c = next(x for x in SCENARIOS if x.id == "S01")
    d = run_pipeline(c.note, c.ticket, RuleBasedAdapter(), cfg)
    assert d.abrechnung == {"arbeitszeit_minuten": 45, "zusatzleistungen": []}
    edited = {"arbeiten": [e.text for e in d.bericht.arbeiten] + ["Zusätzlich Toner im Lager getauscht"]}
    res = approve(d, edited, approver="T", cfg=cfg)
    ab = res.payload["techdoc_abrechnung"]
    assert ab["arbeitszeit_minuten"] == 45 and ab["zusatzleistungen"][0]["eintrag"].startswith("Zusätzlich Toner")
