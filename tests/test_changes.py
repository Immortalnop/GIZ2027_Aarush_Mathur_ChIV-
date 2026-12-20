"""Änderungen suggested from Arbeiten (item 5)."""
from __future__ import annotations

import pytest

from techdoc.changes import is_lasting_change, suggest
from techdoc.models import Bericht, Eintrag, Herkunft
from techdoc.pipeline import run_pipeline

from conftest import ScriptedAdapter


@pytest.mark.parametrize("text,expected", [
    ("Switch durch Cisco CBS350 ersetzt", True),
    ("Druckertreiber neu installiert", True),
    ("Firmware auf 7.2.1 aktualisiert", True),
    ("VLAN 20 auf Port 5 konfiguriert", True),
    ("Altes Benutzerkonto gelöscht", True),
    ("Passwort zurückgesetzt", True),
    ("Router neu gestartet", False),               # restart: not lasting
    ("Toner bestellt", False),
    ("Drucker gereinigt", False),
    ("Update konnte nicht installiert werden", False),
    ("Firmware-Update fehlgeschlagen, aktualisiert wird morgen", False),
    ("Kunde informiert", False),
    ("AD-Konto entsperrt", False),                 # unlocking is not a lasting change
    ("Damit entsperrt", False),
    ("Konto entsperrt und Passwort zurückgesetzt", True),
])
def test_is_lasting_change(text, expected):
    assert is_lasting_change(text) is expected


def B(arb, aend=()):
    return Bericht(ticket_id="T", arbeiten=[Eintrag(text=t, quelle=q) for t, q in arb],
                   aenderungen=[Eintrag(text=t, quelle=q) for t, q in aend])


def test_suggests_missing_change():
    b = B([("Druckertreiber neu installiert", "treiber neu inst."), ("Testdruck ok", "testdruck ok")])
    assert suggest(b) == 1
    s = b.aenderungen[0]
    assert s.text == "Druckertreiber neu installiert" and s.quelle == "treiber neu inst." and s.herkunft == Herkunft.VORSCHLAG


def test_no_duplicate_when_model_already_listed_it():
    b = B([("Switch Cisco SG350 durch CBS350 ersetzt", "switch getauscht")],
          [("Cisco SG350 durch CBS350 ersetzt", "switch getauscht")])
    assert suggest(b) == 0 and len(b.aenderungen) == 1


def test_same_source_counts_as_covered():
    b = B([("Neuen Benutzer angelegt", "user angelegt")], [("Konto für Fr. Roth erstellt", "user angelegt")])
    assert suggest(b) == 0


def test_system_entries_are_ignored_and_no_double_suggestion():
    b = B([("Treiber installiert", "a"), ("Treiber installiert und getestet", "b")])
    b.arbeiten.append(Eintrag(text="Passwort ändern", herkunft=Herkunft.SYSTEM))
    assert suggest(b) == 1          # second entry is too similar to the first suggestion


def test_pipeline_adds_suggestion_with_warning(cfg):
    cfg["pipeline"]["quote_mode"] = "ids"          # the scripted answers cite pieces
    resp = {"arbeiten": [{"text": "Druckertreiber neu installiert", "belege": ["s1"]}], "aenderungen": [],
            "folgeaufgaben": []}
    d = run_pipeline("druckertreiber neu installiert, testdruck ok", {"ticket_id": "T-1"}, ScriptedAdapter([resp]), cfg)
    assert [e.herkunft for e in d.bericht.aenderungen] == [Herkunft.VORSCHLAG]
    assert any("vorgeschlagen" in w for w in d.warnungen)


def test_can_be_switched_off(cfg):
    cfg["pipeline"]["quote_mode"] = "ids"          # the scripted answers cite pieces
    cfg["pipeline"]["suggest_changes"] = False
    resp = {"arbeiten": [{"text": "Druckertreiber neu installiert", "belege": ["s1"]}], "aenderungen": [],
            "folgeaufgaben": []}
    d = run_pipeline("druckertreiber neu installiert", {"ticket_id": "T-1"}, ScriptedAdapter([resp]), cfg)
    assert d.bericht.aenderungen == []


def test_suggestion_survives_approval_and_is_marked(cfg):
    cfg["pipeline"]["quote_mode"] = "ids"          # the scripted answers cite pieces
    from techdoc.pipeline import approve
    resp = {"arbeiten": [{"text": "Druckertreiber neu installiert", "belege": ["s1"]}], "aenderungen": [],
            "folgeaufgaben": []}
    d = run_pipeline("druckertreiber neu installiert", {"ticket_id": "T-1"}, ScriptedAdapter([resp]), cfg)
    res = approve(d, None, approver="T", cfg=cfg)
    assert '"vorschlag"' in str(res.payload).replace("'", '"')


@pytest.mark.parametrize("val,ok", [("true", True), ("nein", False), ("vielleicht", None)])
def test_bool_config(tmp_path, val, ok):
    from techdoc.config import ConfigError, load_config
    p = tmp_path / "c.yaml"
    p.write_text(f"pipeline:\n  suggest_changes: '{val}'\n", "utf-8")
    if ok is None:
        with pytest.raises(ConfigError, match="suggest_changes"):
            load_config(p)
    else:
        assert load_config(p)["pipeline"]["suggest_changes"] is ok
