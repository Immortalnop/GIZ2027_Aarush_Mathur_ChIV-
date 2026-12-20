"""CLI smoke tests (typer CliRunner), file mode into tmp dirs."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from techdoc.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_DYNAMICS_MODE", "file")
    monkeypatch.setenv("TECHDOC_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TECHDOC_ADAPTER", "rule_based")
    monkeypatch.delenv("TECHDOC_USER", raising=False)


def test_run_and_json():
    r = runner.invoke(app, ["run", "S07"])
    assert r.exit_code == 0 and "Geheimnis" in r.output and "Lindner#Empfang2026!" not in r.output
    r = runner.invoke(app, ["run", "S01", "--json"])
    assert json.loads(r.output)["bericht"]["ticket_id"] == "T-2026-1001"


def test_approve_ok_and_blocked(tmp_path):
    r = runner.invoke(app, ["approve", "S07", "--yes", "--user", "u-mkeller"])
    assert r.exit_code == 0 and (tmp_path / "outbox" / "T-2026-1007.json").exists()
    r = runner.invoke(app, ["approve", "S01", "--yes", "--user", "u-mkeller", "--add", "arbeiten:Passwort: Cli!Paste#1"])
    assert r.exit_code == 1 and "blockiert" in r.output and "Cli!Paste#1" not in r.output


def test_approve_with_answers_s05(tmp_path):
    r = runner.invoke(app, ["approve", "S05", "--yes", "--user", "u-mkeller",
                            "--answer", "outlook profil neu angelegt", "--answer", "10:15-10:45"])
    assert r.exit_code == 0, r.output


def test_input_errors(tmp_path):
    bad = tmp_path / "t.json"
    bad.write_text("{kaputt", encoding="utf-8")
    note = tmp_path / "n.txt"
    note.write_text("x", encoding="utf-8")
    assert runner.invoke(app, ["run", "--note", str(note), "--ticket", str(bad)]).exit_code == 2
    assert runner.invoke(app, ["run"]).exit_code != 0
    assert runner.invoke(app, ["approve", "S01", "--yes", "--add", "ohne doppelpunkt"]).exit_code == 2
    r = runner.invoke(app, ["approve", "S01", "--yes", "--user", "u-mkeller", "--add", "foo:bar"])
    assert r.exit_code == 0 and "nicht erkannt" in r.output        # unknown section: kept and flagged


def test_scan_eval_history_scenarios(tmp_path):
    r = runner.invoke(app, ["scan", "-"], input="Passwort: Std!In#2026\n")
    assert r.exit_code == 0 and "Std!In#2026" not in r.stdout
    out = tmp_path / "res.md"
    r = runner.invoke(app, ["eval", "--no-variants", "--only", "S01,S07", "--out", str(out)])
    assert r.exit_code == 0 and out.exists() and out.with_suffix(".json").exists()
    exp = tmp_path / "e.csv"
    exp.write_text("id;text\n1;Kennwort: Hist!Scan#3\n", encoding="utf-8")
    r = runner.invoke(app, ["scan-history", str(exp), "--out", str(tmp_path / "h.md")])
    assert r.exit_code == 0 and "Hist!Scan#3" not in (tmp_path / "h.md").read_text(encoding="utf-8")
    assert runner.invoke(app, ["scenarios"]).exit_code == 0


def test_approve_needs_a_known_user_with_the_right_role(tmp_path):
    r = runner.invoke(app, ["approve", "S01", "--yes", "--user", "u-lpeters"])
    assert r.exit_code == 2 and "nicht freigeben" in r.output
    r = runner.invoke(app, ["approve", "S01", "--yes", "--user", "niemand"])
    assert r.exit_code == 2 and "Unbekannter Benutzer" in r.output
    r = runner.invoke(app, ["approve", "S01", "--yes"])
    assert r.exit_code == 2 and "Nicht angemeldet" in r.output
    assert not (tmp_path / "outbox").exists()


def test_audit_records_user_id_and_role(tmp_path):
    r = runner.invoke(app, ["approve", "S01", "--yes", "--user", "S. Otto"])
    assert r.exit_code == 0
    line = json.loads((tmp_path / "audit.jsonl").read_text("utf-8").splitlines()[-1])
    assert line["approver"] == "S. Otto" and line["approver_id"] == "u-sotto" and line["approver_rolle"] == "teamleitung"


def test_users_command():
    r = runner.invoke(app, ["users"])
    assert r.exit_code == 0 and "u-mkeller" in r.output and "azubi" in r.output


def test_user_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_USER", "u-jbrandt")
    assert runner.invoke(app, ["approve", "S01", "--yes"]).exit_code == 0
