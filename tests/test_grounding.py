"""Phase 4b: hallucination checks. Planted fake entries must be caught; real ones must survive."""
from __future__ import annotations

import pytest

from techdoc import grounding
from techdoc.adapters import RuleBasedAdapter
from techdoc.models import Bericht, Eintrag, Herkunft, Ticket
from techdoc.pipeline import run_pipeline

from conftest import SCENARIOS, ScriptedAdapter, case_ids

S03_NOTE = next(c for c in SCENARIOS if c.id == "S03").note
TICKET = Ticket(ticket_id="T-1", kunde="Praxis Dr. Hoffmann", techniker="M. Keller")


def _check(text: str, quelle: str, sec: str = "arbeiten", note: str = S03_NOTE):
    b = Bericht(ticket_id="T-1", kunde=TICKET.kunde, techniker=TICKET.techniker,
                **{sec: [Eintrag(text=text, quelle=quelle)]})
    clean, violations, removed = grounding.check(b, note, TICKET)
    return {v.regel for v in violations}, removed


@pytest.mark.parametrize("text,quelle,rule", [
    ("Firmware des Switches aktualisiert", "config vom backup eingespielt", "handlung"),
    ("Firmware des Switches aktualisiert", "Firmware des Switches aktualisiert", "quelle"),
    ("VLAN 30 für Drucker angelegt", "VLAN 10 (praxis) + VLAN 20 (gäste-wlan) angelegt", "zahl"),
    ("Switch Cisco CBS350-48P eingebaut", "alter switch Cisco SG350-28 getauscht gg neuen Cisco CBS350-24P", "entitaet"),
    ("Mit Hr. Schmidt getestet", "alle räume getestet, netz läuft wieder", "entitaet"),
    ("Passwort [GEHEIMNIS:PASSWORT_9] gesetzt", "alle räume getestet", "platzhalter"),
    ("Netzwerk getestet", "", "quelle_fehlt"),
    ("Toner ersetzt", "alle räume getestet, netz läuft wieder", "handlung"),
])
def test_planted_fakes_are_caught(text, quelle, rule):
    rules, removed = _check(text, quelle)
    assert rule in rules and len(removed) == 1


def test_toner_example_from_qwen3_probe():
    """Real qwen3:8b hallucination seen during model selection: 'Toner ersetzt' from 'toner fast leer'."""
    note = "toner fast leer -> neuer toner bestellen"
    rules, removed = _check("Toner ersetzt", "toner fast leer", "aenderungen", note)
    assert "handlung" in rules and removed


def test_toner_claim_with_full_line_as_source_still_caught():
    """A model cannot launder 'ersetzt' through a source that only says 'neuer toner bestellen'."""
    note = "toner fast leer -> neuer toner bestellen"
    rules, removed = _check("Toner ersetzt", note, "aenderungen", note)
    assert "handlung" in rules and removed


@pytest.mark.parametrize("text,quelle,note", [
    ("Windows 11 23H2 mit allen Updates installiert", "win11 23H2 + alle updates", "win11 23H2 + alle updates"),
    ("Röntgen-PC mit IPv6-Adresse fe80::1a2b dokumentiert", "Röntgen-PC: IPv6 fe80::1a2b", "Röntgen-PC: IPv6 fe80::1a2b"),
    ("Connection String in appsettings.json aktualisiert", "neuen connection string in appsettings.json eingetragen",
     "neuen connection string in appsettings.json eingetragen"),
    ("WLAN-Verbindung neu eingerichtet", "dabei gleich wlan neu verbunden", "dabei gleich wlan neu verbunden"),
])
def test_qwen3_rephrasings_survive(text, quelle, note):
    """False positives observed in the qwen3:8b evaluation run, fixed and pinned here."""
    rules, removed = _check(text, quelle, note=note)
    assert not removed, rules


def test_result_only_is_not_an_activity():
    rules, removed = _check("Outlook-Problem behoben", "erledigt, läuft wieder", note="erledigt, läuft wieder")
    assert "keine_taetigkeit" in rules and removed


@pytest.mark.parametrize("text,quelle", [
    ("Defekten Switch Cisco SG350-28 gegen Cisco CBS350-24P getauscht",
     "alter switch Cisco SG350-28 getauscht gg neuen Cisco CBS350-24P"),
    ("Konfiguration aus dem Backup eingespielt", "config vom backup eingespielt"),
    ("Uplink-Port 24 als Trunk konfiguriert", "uplink port 24 als trunk"),
    ("Netzwerk in zwei Behandlungsräumen getestet", "kein netz in behandlungsraum 2+3"),
])
def test_legitimate_rephrasing_survives(text, quelle):
    rules, removed = _check(text, quelle)
    assert not removed, rules


def test_number_normalisation():
    note = "app neu gestartet, 1.240 datensätze nachgeladen, vor ort 09:10 - 09:55"
    for text in ("1240 Datensätze nachgeladen", "1.240 Datensätze nachgeladen"):
        rules, removed = _check(text, "1.240 datensätze nachgeladen", note=note)
        assert not removed, rules
    rules, removed = _check("Einsatz von 9:10 bis 9:55", "vor ort 09:10 - 09:55", note=note)
    assert "zahl" not in rules


def test_ticket_header_is_forced_to_ticket():
    b = Bericht(ticket_id="FAKE", kunde="Erfunden GmbH", techniker="X")
    clean, violations, _ = grounding.check(b, "note", TICKET)
    assert clean.ticket_id == "T-1" and clean.kunde == TICKET.kunde
    assert {v.regel for v in violations} == {"ticket_feld"}


def test_system_and_technician_entries_are_not_grounded():
    b = Bericht(ticket_id="T-1", kunde=TICKET.kunde, techniker=TICKET.techniker,
                folgeaufgaben=[Eintrag(text="Passwort rotieren", herkunft=Herkunft.SYSTEM),
                               Eintrag(text="Kunde zurückrufen", herkunft=Herkunft.TECHNIK)])
    clean, violations, removed = grounding.check(b, "x", TICKET)
    assert len(clean.folgeaufgaben) == 2 and not removed


@pytest.mark.parametrize("case", SCENARIOS, ids=case_ids(SCENARIOS))
def test_rule_based_output_fully_grounded(case, cfg):
    d = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
    assert d.entfernt == [], [(r.eintrag.text, r.gruende) for r in d.entfernt]


def test_s03_injected_fake_item_end_to_end(cfg):
    """Plan check: inject 'Firmware aktualisiert' into an S03 result -> must be removed."""
    s03 = next(c for c in SCENARIOS if c.id == "S03")
    real = RuleBasedAdapter().extract(s03.note)
    real["aenderungen"].append({"text": "Firmware des Switches auf 3.4.1 aktualisiert",
                                "quelle": "config vom backup eingespielt"})
    d = run_pipeline(s03.note, s03.ticket, ScriptedAdapter([real]), cfg)
    assert all("Firmware" not in e.text for e in d.bericht.aenderungen)
    assert any("Firmware" in r.eintrag.text for r in d.entfernt)


def test_s05_produces_no_activities(cfg):
    s05 = next(c for c in SCENARIOS if c.id == "S05")
    fake = {"arbeiten": [{"text": "Outlook-Profil repariert", "quelle": "erledigt, läuft wieder"}],
            "aenderungen": [], "folgeaufgaben": []}
    d = run_pipeline(s05.note, s05.ticket, ScriptedAdapter([fake]), cfg)
    assert d.bericht.arbeiten == [] and len(d.rueckfragen) >= 1
