"""Regression tests for the bugs found in the edge-case review (one test group per bug)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from techdoc.adapters import RuleBasedAdapter
from techdoc.cli import app
from techdoc.config import ConfigError, load_config
from techdoc.dynamics import WriteBlocked
from techdoc.edits import map_section, parse_edit, rows_to_entries
from techdoc.guardrail import RedactionContext, scan_and_redact, scan_obj
from techdoc.history_scan import UnsupportedFormat, read_records
from techdoc.models import Bericht, Eintrag, Herkunft
from techdoc.pipeline import approve, run_pipeline
from techdoc.textio import decode_bytes

from conftest import ScriptedAdapter, read_all

runner = CliRunner()
EMPTY = {"arbeiten": [], "aenderungen": [], "folgeaufgaben": []}


def _draft(cfg, note="treiber neu installiert, testdruck ok, 10:00-10:30", ticket=None):
    return run_pipeline(note, ticket or {"ticket_id": "T-E"}, RuleBasedAdapter(), cfg)


# ------------------------------------------------ 1. secret as a JSON field name
def test_secret_in_json_key_never_reaches_model_or_draft(cfg):
    ad = ScriptedAdapter([EMPTY])
    d = run_pipeline("drucker getestet", {"ticket_id": "T", "WLAN Passwort Gast!Key#77": "siehe oben"}, ad, cfg)
    assert "Gast!Key#77" not in ad.last_prompt and "Gast!Key#77" not in d.model_dump_json()
    assert d.findings


def test_scan_obj_key_redaction_keeps_structure_and_paths_clean():
    clean, f = scan_obj({"a": {"Kennwort: Sx9!keyname": "v", "Kennwort: Zz8!keyname": "w"}}, RedactionContext())
    assert len(clean["a"]) == 2 and all("Sx9" not in k and "Zz8" not in k for k in clean["a"])
    assert all("Sx9" not in x.feld and "Zz8" not in x.feld for x in f)


# ------------------------------------------------ 2. missed login forms
@pytest.mark.parametrize("text,secret", [
    ("Passwort - Abc!1234x", "Abc!1234x"),
    ("Kennwort – Qw3rtz!9", "Qw3rtz!9"),
    ("Router-Login: admin/admin123", "admin123"),
    ("Zugang: admin / Tr0ub4dor&3", "Tr0ub4dor&3"),
    ("login admin/Sommer2026!, danach getestet", "Sommer2026!"),
    ("Benutzerkonto: buchhaltung / Lohn#2026x", "Lohn#2026x"),
    # filler words before the colon, a dot in the user name, the user:password form
    ("Admin-Login dafür: admin.brandt / Kanzlei#4711 (bitte rotieren)", "Kanzlei#4711"),
    ("Login für Fr. Yilmaz: yilmaz / Lohn#2026x", "Lohn#2026x"),
    ("Login: admin.brandt:Kanzlei#4711", "Kanzlei#4711"),
])
def test_login_forms_redacted(text, secret):
    out, f = scan_and_redact(text, RedactionContext())
    assert secret not in out and f


@pytest.mark.parametrize("text", [
    "Anmeldung: Outlook/Teams getestet", "Login über https://portal.office.com/login geprüft",
    "Zugang zum Serverraum über Tür 2/OG", "Anmeldung 3/5 fehlgeschlagen", "Zugang: VPN/Citrix eingerichtet",
    "Login-Seite /owa/auth erreichbar", "Zugang Laufwerk S:/Daten freigegeben", "Passwort - zurückgesetzt",
    "Passwort - siehe Doku", "Kennwort - Kunde vergibt neues selbst", "Passwort-Richtlinie - Mindestlänge 12",
    "Drucker - Treiber neu", "Zugang: Fr. Roth / Empfang eingerichtet", "Login 09:00/09:30",
    "Login 09:00", "Login geprüft: 10:30", "Login dafür: Outlook/Teams getestet", "Zugang für Kunden: VPN/Citrix",
])
def test_login_rules_do_not_overredact(text):
    assert scan_and_redact(text, RedactionContext())[1] == []


# ------------------------------------------------ 3. UI row deletion keeps provenance
ORIG = [Eintrag(text="AD konto entsperrt", quelle="AD konto entsperrt"),
        Eintrag(text="Passwort zurückgesetzt", quelle="passwort zurückgesetzt"),
        Eintrag(text="Anmeldung getestet", quelle="anmeldung mit ihr getestet")]


def test_deleting_first_row_keeps_sources():
    rows = [{"_id": 1, "Eintrag": "Passwort zurückgesetzt"}, {"_id": 2, "Eintrag": "Anmeldung getestet"}]
    out = rows_to_entries(rows, ORIG)
    assert [(e.quelle, e.herkunft) for e in out] == [("passwort zurückgesetzt", Herkunft.MODELL),
                                                     ("anmeldung mit ihr getestet", Herkunft.MODELL)]


def test_reorder_edit_and_new_rows():
    nan = float("nan")
    rows = [{"_id": 2, "Eintrag": "Anmeldung getestet"},
            {"_id": 0, "Eintrag": "AD-Konto entsperrt (geändert)"},
            {"_id": nan, "Eintrag": "Kundin eingewiesen"},
            {"_id": None, "Eintrag": nan}, {"_id": 1, "Eintrag": "   "}]
    out = rows_to_entries(rows, ORIG)
    assert [e.text for e in out] == ["Anmeldung getestet", "AD-Konto entsperrt (geändert)", "Kundin eingewiesen"]
    assert out[0].herkunft == Herkunft.MODELL
    assert out[1].herkunft == Herkunft.TECHNIK and out[1].quelle == "AD konto entsperrt"   # edited keeps evidence
    assert out[2].herkunft == Herkunft.TECHNIK and out[2].quelle == ""


# ------------------------------------------------ 4/7. edit shapes (CLI YAML, API dicts)
@pytest.mark.parametrize("edited,expected", [
    ({"arbeiten": ["Treiber installiert", None, "  "]}, ["Treiber installiert"]),
    ({"arbeiten": "Treiber installiert"}, ["Treiber installiert"]),           # one line, not letters
    ({"arbeiten": ["Treiber installiert"], "aenderungen": None}, ["Treiber installiert"]),
    ({"arbeiten": [42, {"text": "Kabel getauscht", "quelle": "kabel getauscht"}]}, ["42", "Kabel getauscht"]),
])
def test_edit_shapes(edited, expected):
    assert [e.text for e in parse_edit(edited, Bericht(ticket_id="T")).bericht.arbeiten] == expected


@pytest.mark.parametrize("edited", [
    {"arbeiten": [True]}, {"arbeiten": [["verschachtelt"]]}, {"arbeiten": {"a": 1}},
    {"arbeiten": [{"text": ["x"]}]},
])
def test_invalid_edit_shapes_block_cleanly(cfg, edited):
    with pytest.raises(WriteBlocked) as e:
        approve(_draft(cfg), edited, approver="T", cfg=cfg)
    assert any("ungültig" in r or "erwartet" in r or "muss Text" in r for r in e.value.reasons)


def test_validation_error_never_echoes_values(cfg):
    with pytest.raises(WriteBlocked) as e:
        approve(_draft(cfg), {"arbeiten": [{"text": ["Passwort: Echo!Val#9"]}]}, approver="T", cfg=cfg)
    assert "Echo!Val#9" not in str(e.value)


def test_unchanged_lines_keep_provenance_via_dict(cfg):
    d = _draft(cfg)
    texts = {s: [e.text for e in d.bericht.section(s)] for s in ("arbeiten", "aenderungen", "folgeaufgaben")}
    res = approve(d, texts, approver="T", cfg=cfg)
    assert res.edit_rate == 0.0
    assert all(x["herkunft"] == "modell" for x in res.payload["techdoc_bericht"]["arbeiten"])


# ------------------------------------------------ minor 1: section names mapped or flagged
@pytest.mark.parametrize("name,sec", [
    ("Arbeiten", "arbeiten"), ("arbeit", "arbeiten"), ("Arbieten", "arbeiten"), ("Tätigkeiten", "arbeiten"),
    ("Arbeiten vor Ort", "arbeiten"), ("Work done", "arbeiten"), ("Änderungen", "aenderungen"),
    ("aenderung", "aenderungen"), ("Changes", "aenderungen"), ("Folgeaufgaben", "folgeaufgaben"),
    ("To-Do", "folgeaufgaben"), ("Offene Punkte", "folgeaufgaben"), ("Next steps", "folgeaufgaben"),
    ("Bemerkung", None), ("Material", None), ("xy", None), ("", None), ("Kunde sagt", None),
])
def test_map_section(name, sec):
    assert map_section(name) == sec


def test_mapped_section_is_used_and_noted(cfg):
    res = approve(_draft(cfg), {"Tätigkeiten": ["Treiber neu installiert"], "To-Do": ["Toner bestellen"]},
                  approver="T", cfg=cfg)
    rep = res.payload["techdoc_bericht"]
    assert [x["text"] for x in rep["arbeiten"]] == ["Treiber neu installiert"]
    assert [x["text"] for x in rep["folgeaufgaben"]] == ["Toner bestellen"]
    assert any("Tätigkeiten" in h and "arbeiten" in h for h in res.hinweise)


def test_unknown_section_is_kept_flagged_and_written(cfg, tmp_path):
    res = approve(_draft(cfg), {"arbeiten": ["Treiber neu installiert"], "Material": ["2x Netzwerkkabel 5 m"]},
                  approver="T", cfg=cfg)
    assert res.payload["techdoc_nicht_zugeordnet"] == [{"abschnitt": "Material", "text": "2x Netzwerkkabel 5 m"}]
    assert any("Material" in h and "nicht erkannt" in h for h in res.hinweise)
    assert res.audit["unassigned_entries"] == 1
    assert "Netzwerkkabel" not in (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")


def test_unknown_section_change_counts_as_new_content(cfg):
    d = _draft(cfg)
    r1 = approve(d, {"arbeiten": ["Treiber neu installiert"], "Material": ["1 Kabel"]}, approver="T", cfg=cfg)
    r2 = approve(d, {"arbeiten": ["Treiber neu installiert"], "Material": ["2 Kabel"]}, approver="T", cfg=cfg)
    assert (r1.status, r2.status) == ("geschrieben", "geschrieben")


@pytest.mark.parametrize("edited", [
    {"arbeiten": ["Treiber neu installiert"], "Material": ["Passwort: Unk!Sec#11"]},
    {"arbeiten": ["Treiber neu installiert"], "Passwort: Unk!Sec#11": ["Kabel"]},
    {"arbeiten": ["Treiber neu installiert"], "Bemerkung": ["Unk!Sec#11 ist das neue Passwort"]},
])
def test_secret_in_unknown_section_blocks_without_echo(cfg, tmp_path, edited):
    with pytest.raises(WriteBlocked) as e:
        approve(_draft(cfg), edited, approver="T", cfg=cfg)
    assert "Unk!Sec#11" not in str(e.value) and "Unk!Sec#11" not in read_all(tmp_path)


def test_fingerprint_also_covers_unknown_sections(cfg):
    d = _draft(cfg, note="router neu gestartet, neues passwort: sonnenblume, 10:00-10:30")
    with pytest.raises(WriteBlocked, match="wieder eingefügt"):
        approve(d, {"arbeiten": ["Router neu gestartet"], "Notizen": ["sonnenblume"]}, approver="T", cfg=cfg)


def test_only_unknown_sections_is_still_empty(cfg):
    with pytest.raises(WriteBlocked, match="leer"):
        approve(_draft(cfg), {"Material": ["Kabel"]}, approver="T", cfg=cfg)


# ------------------------------------------------ 5. Windows files
def test_decode_bytes_variants():
    assert decode_bytes(b'\xef\xbb\xbf{"a": 1}') == '{"a": 1}'
    assert decode_bytes("Büro".encode("cp1252")) == "Büro"
    assert decode_bytes(b"\x81\x8d") == "\x81\x8d"           # undefined in cp1252: latin-1 fallback


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_DYNAMICS_MODE", "file")
    monkeypatch.setenv("TECHDOC_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    return tmp_path


def test_cli_reads_bom_ticket_and_cp1252_note(cli_env):
    (cli_env / "t.json").write_bytes(b'\xef\xbb\xbf{"ticket_id": "T-BOM"}')
    (cli_env / "n.txt").write_bytes("Drucker im Büro getauscht, Passwort: Cp!1252x, 10:00-10:30".encode("cp1252"))
    r = runner.invoke(app, ["run", "--note", str(cli_env / "n.txt"), "--ticket", str(cli_env / "t.json")])
    assert r.exit_code == 0, r.output
    assert "T-BOM" in r.output and "Cp!1252x" not in r.output


def test_cli_scan_missing_file(cli_env):
    assert runner.invoke(app, ["scan", str(cli_env / "fehlt.txt")]).exit_code == 2


# ------------------------------------------------ 6. unsupported export formats
@pytest.mark.parametrize("name", ["export.xlsx", "export.xls", "export.pdf", "export"])
def test_history_rejects_unsupported(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(b"PK\x03\x04binary")
    with pytest.raises(UnsupportedFormat):
        read_records(p)
    r = runner.invoke(app, ["scan-history", str(p)])
    assert r.exit_code == 2 and "nicht unterstützt" in r.output


def test_history_bom_csv(tmp_path):
    p = tmp_path / "e.csv"
    p.write_bytes(b"\xef\xbb\xbfTicket;Notiz\nT-1;ok\n")
    assert read_records(p)[0]["Ticket"] == "T-1"


# ------------------------------------------------ minor: config validation
@pytest.mark.parametrize("yaml_text,msg", [
    ("adapter: [unclosed\n", "kein gültiges YAML"),
    ("dynamics:\n  mode: htttp\n", "dynamics.mode"),
    ("ollama:\n  timeout_s: abc\n", "ollama.timeout_s"),
    ("pipeline:\n  max_questions: true\n", "pipeline.max_questions"),
    ("pipeline:\n  max_note_chars: 5\n", "mindestens"),
    ("- eine\n- liste\n", "Zuordnung"),
    ("ollama: 5\n", "ollama"),
])
def test_config_errors_are_readable(tmp_path, yaml_text, msg):
    p = tmp_path / "c.yaml"
    p.write_text(yaml_text, encoding="utf-8")
    with pytest.raises(ConfigError, match=msg):
        load_config(p)


def test_config_mode_is_normalised(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("dynamics:\n  mode: ' FILE '\npipeline:\n  max_questions: '2'\n", encoding="utf-8")
    c = load_config(p)
    assert c["dynamics"]["mode"] == "file" and c["pipeline"]["max_questions"] == 2


def test_cli_reports_config_error(cli_env, monkeypatch):
    (cli_env / "bad.yaml").write_text("ollama:\n  timeout_s: abc\n", encoding="utf-8")
    monkeypatch.setenv("TECHDOC_CONFIG", str(cli_env / "bad.yaml"))
    r = runner.invoke(app, ["run", "S01"])
    assert r.exit_code == 2 and "Traceback" not in r.output


# ------------------------------------------------ minor: time question
@pytest.mark.parametrize("note", ["drucker getauscht, von 9 bis 10", "drucker getauscht, von 9:15 bis 10:00",
                                  "drucker getauscht, von 9 Uhr bis 10"])
def test_von_bis_counts_as_time(cfg, note):
    assert "zeit" not in [q.regel for q in _draft(cfg, note=note).rueckfragen]


def test_pipeline_accepts_bom_ticket_string(cfg):
    assert _draft(cfg, ticket='\ufeff{"ticket_id": "T-BOM"}').bericht.ticket_id == "T-BOM"
