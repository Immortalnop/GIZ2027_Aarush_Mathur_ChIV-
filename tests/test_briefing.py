"""Briefing before a visit (item 16)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from typer.testing import CliRunner

from techdoc.adapters import RuleBasedAdapter
from techdoc.briefing import build
from techdoc.cli import app
from techdoc.config import resolve_path
from techdoc.pipeline import approve, run_pipeline
from techdoc.secret_registry import SecretRegistry, load_key, registry_path

PW = "Tq8!mZr4Kp2x"     # invented


def _approve(cfg, tid, kunde, note, edited):
    d = run_pipeline(note, {"ticket_id": tid, "kunde": kunde}, RuleBasedAdapter(), cfg)
    return approve(d, edited, approver="T", cfg=cfg)


def test_briefing_from_earlier_reports(cfg):
    _approve(cfg, "T-1", "Bäckerei Hahn", f"Router getauscht. Admin-Passwort: {PW}",
             {"arbeiten": ["Router getauscht"], "aenderungen": ["Router FritzBox 7590 statt 7490"],
              "folgeaufgaben": ["USV-Akku in 3 Monaten prüfen"]})
    _approve(cfg, "T-2", "Kanzlei Roth", "Drucker geprüft", {"arbeiten": ["Drucker geprüft"]})
    reg = SecretRegistry(registry_path(cfg), load_key())
    b = build("bäckerei  hahn", resolve_path(cfg, "outbox"), reg)
    md = b.markdown()
    assert [e["ticket"] for e in b.einsaetze] == ["T-1"]                      # other customers stay out
    assert "USV-Akku in 3 Monaten prüfen" in md and "FritzBox 7590" in md
    assert "1 Zugangsdatum" in md and PW not in md                           # counts, never values
    assert "Kanzlei" not in md


def test_old_changes_drop_out_but_visits_stay(cfg):
    _approve(cfg, "T-1", "A", "x geprüft", {"arbeiten": ["x geprüft"], "aenderungen": ["Switch getauscht"]})
    later = datetime.now(timezone.utc) + timedelta(days=400)
    b = build("A", resolve_path(cfg, "outbox"), None, now=later)
    assert b.einsaetze and not b.aenderungen


def test_unknown_customer_and_current_ticket_excluded(cfg):
    _approve(cfg, "T-1", "A", "x geprüft", {"arbeiten": ["x geprüft"]})
    assert build("Unbekannt GmbH", resolve_path(cfg, "outbox")).empty()
    assert build("A", resolve_path(cfg, "outbox"), exclude_ticket="T-1").empty()
    assert "Keine früheren" in build("Unbekannt GmbH", resolve_path(cfg, "outbox")).markdown()


def test_cli(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "logs" / "audit.jsonl"))
    _approve(cfg, "T-1", "A", "x geprüft", {"arbeiten": ["x geprüft"], "folgeaufgaben": ["Firmware nachziehen"]})
    r = CliRunner().invoke(app, ["briefing", "A"])
    assert r.exit_code == 0 and "Firmware nachziehen" in r.output


def test_reports_written_through_the_mock_server_are_found(cfg, tmp_path):
    """Docker: the mock writes to outbox/dynamics/, the app reads outbox/: both count, once each."""
    import json
    _approve(cfg, "T-1", "Bäckerei Hahn", "Router getauscht", {"arbeiten": ["Router getauscht"]})
    out = resolve_path(cfg, "outbox")
    (out / "dynamics").mkdir(exist_ok=True)
    first = next(out.glob("*.json"))
    (out / "dynamics" / first.name).write_text(first.read_text("utf-8"), "utf-8")      # same report via HTTP
    p = json.loads(first.read_text("utf-8"))
    p["msdyn_name"], p["techdoc_meta"]["approved_at"] = "T-9", "2026-12-01T10:00:00+00:00"
    (out / "dynamics" / "T-9.json").write_text(json.dumps(p), "utf-8")
    (out / "dynamics" / "kaputt.json").write_text("[1, 2]", "utf-8")                     # not a report
    b = build("Bäckerei Hahn", out)
    assert sorted(e["ticket"] for e in b.einsaetze) == ["T-1", "T-9"]
