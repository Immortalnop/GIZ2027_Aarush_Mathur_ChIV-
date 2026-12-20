"""Quotes by sentence number: numbered pieces, exact quotes, grounding per piece."""
from __future__ import annotations

import pytest

from techdoc.extract import SCHEMA_IDS, SYSTEM_PROMPT, SYSTEM_PROMPT_IDS
from techdoc.pipeline import run_pipeline
from techdoc.segments import JOIN, build, split_line

from conftest import ScriptedAdapter

TICKET = {"ticket_id": "T-1", "kunde": "Praxis Dr. Maus", "techniker": "A. Test",
          "beschreibung": "Scanner defekt. Bitte prüfen"}
NOTE = ("kd. meldet scanner im EG geht nicht. usb kabel getauscht, twain treiber neu inst. (v3.2), testscan ok\n"
        "nas firmware auf 7.2.1 aktualisiert\n"
        "offen: angebot für 2. scanner, rückruf fr. lang wg. termin")


# ------------------------------------------------------------------ segmentation
@pytest.mark.parametrize("line,pieces", [
    ("usb kabel getauscht, testscan ok", ["usb kabel getauscht", "testscan ok"]),
    ("Fr. Roth informiert", ["Fr. Roth informiert"]),                       # abbreviation, no split
    ("twain treiber neu inst. (v3.2)", ["twain treiber neu inst. (v3.2)"]),
    ("Port 1, 2 und 3 geprüft", ["Port 1, 2 und 3 geprüft"]),               # list of numbers
    ("firmware 7.2.1 drauf. danach ok", ["firmware 7.2.1 drauf.", "danach ok"]),
    ("router neu - läuft; kunde informiert", ["router neu", "läuft", "kunde informiert"]),
    ("a, b", ["a, b"]),                                                      # glued fragment keeps the comma
    ("   ", []),
])
def test_split_line(line, pieces):
    assert split_line(line) == pieces


def test_every_piece_is_an_exact_slice():
    s = build(NOTE, TICKET)
    for k, v in s.pieces.items():
        assert v in (NOTE if k.startswith("s") else TICKET["beschreibung"])
    assert s.numbered_note().startswith("[s1] kd. meldet scanner im EG geht nicht.")
    assert s.numbered_ticket() == "[t1] Scanner defekt. [t2] Bitte prüfen"     # one line, markers inline


def test_pieces_keep_their_line_context():
    """S04 lesson: a piece split off a TODO line must still show the TODO to the model."""
    s = build("alte restore points gelöscht, job neu gestartet\nTODO: angebot neue platten, retention auf 14 tage umstellen")
    assert s.numbered_note().splitlines() == [
        "[s1] alte restore points gelöscht, [s2] job neu gestartet",
        "[s3] TODO: angebot neue platten, [s4] retention auf 14 tage umstellen",
    ]
    assert s.pieces["s4"] == "retention auf 14 tage umstellen"
    assert build("drucker tot - kabel neu; test ok").numbered_note() == "[s1] drucker tot - [s2] kabel neu; [s3] test ok"


def test_resolve():
    s = build(NOTE)
    assert s.resolve(["s2"]) == "usb kabel getauscht"
    assert s.resolve(["s4", "s2"]) == "usb kabel getauscht" + JOIN + "testscan ok"   # note order
    assert s.resolve("s2, [s4]") == s.resolve(["s2", "s4"])
    assert s.resolve(["s99", "x"]) == "" and s.resolve(None) == ""


def test_prompt_and_schema():
    assert '"belege"' in SYSTEM_PROMPT_IDS and "[s2]" in SYSTEM_PROMPT_IDS
    assert SCHEMA_IDS["properties"]["arbeiten"]["items"]["required"] == ["text", "belege"]
    assert "quelle" in SYSTEM_PROMPT        # text mode keeps the old prompt for A/B comparisons


# ------------------------------------------------------------------ through the pipeline
def run(resp, cfg, mode="ids", note=NOTE, ticket=TICKET, adapter=None):
    cfg["pipeline"]["quote_mode"] = mode
    ad = adapter or ScriptedAdapter([resp])
    return run_pipeline(note, ticket, ad, cfg), ad


def test_ids_become_exact_quotes(cfg):
    d, ad = run({"arbeiten": [{"text": "USB-Kabel getauscht", "belege": ["s2"]},
                              {"text": "Testscan durchgeführt, erfolgreich", "belege": ["s4"]}],
                 "aenderungen": [{"text": "NAS-Firmware auf 7.2.1 aktualisiert", "belege": ["s5"]}],
                 "folgeaufgaben": [{"text": "Angebot für zweiten Scanner erstellen", "belege": ["s6"]}]}, cfg)
    assert [e.quelle for e in d.bericht.arbeiten] == ["usb kabel getauscht", "testscan ok"]
    assert d.bericht.aenderungen[0].quelle == "nas firmware auf 7.2.1 aktualisiert" and not d.entfernt
    assert "[s2] usb kabel getauscht" in ad.last_prompt and "<ticket_belege>" in ad.last_prompt


def test_several_pieces_far_apart_pass_grounding(cfg):
    d, _ = run({"arbeiten": [{"text": "USB-Kabel getauscht und NAS-Firmware auf 7.2.1 aktualisiert",
                              "belege": ["s2", "s5"]}], "aenderungen": [], "folgeaufgaben": []}, cfg)
    assert len(d.bericht.arbeiten) == 1 and JOIN in d.bericht.arbeiten[0].quelle and not d.entfernt


def test_piece_with_ellipsis_in_the_note_still_grounds(cfg):
    note = "drucker getestet ... geht wieder, toner getauscht"
    d, _ = run({"arbeiten": [{"text": "Toner getauscht", "belege": ["s1", "s2"]}], "aenderungen": [],
                "folgeaufgaben": []}, cfg, note=note)
    assert len(d.bericht.arbeiten) == 1


def test_unknown_or_missing_ids_are_removed(cfg):
    d, _ = run({"arbeiten": [{"text": "USB-Kabel getauscht", "belege": ["s77"]},
                             {"text": "Testscan durchgeführt", "belege": []}],
                "aenderungen": [], "folgeaufgaben": []}, cfg)
    assert d.bericht.arbeiten == [] and all("quelle_fehlt" in x.gruende for x in d.entfernt)


def test_action_not_in_cited_piece_is_still_caught(cfg):
    # the cited piece exists, but says nothing about replacing a scanner
    d, _ = run({"arbeiten": [{"text": "Scanner ersetzt", "belege": ["s4"]}], "aenderungen": [], "folgeaufgaben": []}, cfg)
    assert d.bericht.arbeiten == [] and "handlung" in d.entfernt[0].gruende


def test_ticket_pieces_can_be_cited(cfg):
    d, _ = run({"arbeiten": [], "aenderungen": [],
                "folgeaufgaben": [{"text": "Scanner prüfen", "belege": ["t2"]}]}, cfg)
    assert d.bericht.folgeaufgaben[0].quelle == "Bitte prüfen"


def test_secret_never_appears_in_pieces_or_prompt(cfg):
    note = NOTE + "\nneues WLAN PW: Kq7#pLm2!xR9"
    d, ad = run({"arbeiten": [{"text": "WLAN-Passwort geändert", "belege": ["s8"]}],
                 "aenderungen": [], "folgeaufgaben": []}, cfg, note=note)
    assert "Kq7#pLm2!xR9" not in ad.last_prompt and "Kq7#pLm2!xR9" not in d.model_dump_json()
    assert "[GEHEIMNIS:" in d.bericht.arbeiten[0].quelle


def test_text_mode_still_works(cfg):
    d, ad = run({"arbeiten": [{"text": "USB-Kabel getauscht", "quelle": "usb kabel getauscht"}],
                 "aenderungen": [], "folgeaufgaben": []}, cfg, mode="text")
    assert d.bericht.arbeiten[0].quelle == "usb kabel getauscht" and "[s1]" not in ad.last_prompt


def test_cloud_adapter_gets_masked_pieces_and_quotes_are_unmasked(cfg):
    class Cloud(ScriptedAdapter):
        is_cloud = True
    note = "Dr. Maus angerufen, drucker neu gestartet"
    resp = {"arbeiten": [{"text": "Drucker neu gestartet", "belege": ["s2"]},
                         {"text": "Kunde angerufen", "belege": ["s1"]}], "aenderungen": [], "folgeaufgaben": []}
    d, ad = run(resp, cfg, note=note, adapter=Cloud([resp]))
    assert "Maus" not in ad.last_prompt.split("<ticket>")[-1]
    assert [e.quelle for e in d.bericht.arbeiten] == ["drucker neu gestartet", "Dr. Maus angerufen"]


def test_config_rejects_unknown_quote_mode(tmp_path):
    from techdoc.config import ConfigError, load_config
    p = tmp_path / "config.yaml"
    p.write_text("pipeline:\n  quote_mode: zitat\n", "utf-8")
    with pytest.raises(ConfigError, match="quote_mode"):
        load_config(p)
