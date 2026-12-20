"""Explained redactions and team-lead-approved "not a secret" exceptions (item 17)."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

from techdoc import identity
from techdoc.adapters import RuleBasedAdapter
from techdoc.cli import app
from techdoc.dynamics import WriteBlocked
from techdoc.explain import explain, shape
from techdoc.pipeline import approve, propose_not_secret, run_pipeline
from techdoc.secret_registry import SecretRegistry, load_key, registry_path

from conftest import read_all

TOKEN = "Kx7Qm2Lp9Rz4Wt8Vn3Yb"       # invented; looks random, here it is (say) an asset label
NOTE = f"Etikett am Gerät: {TOKEN} notiert, Drucker getestet"
TICKET = {"ticket_id": "T-1", "kunde": "Bäckerei Hahn"}
TECH, LEAD = identity.find_user("u-mkeller"), identity.find_user("u-sotto")


def draft(cfg, kunde="Bäckerei Hahn", tid="T-1", note=NOTE):
    return run_pipeline(note, {"ticket_id": tid, "kunde": kunde}, RuleBasedAdapter(), cfg)


def test_every_finding_is_explained(cfg):
    d = run_pipeline("Passwort: Ab3!cdEf9\nKey AKIAABCDEFGHIJKLMNOP\n" + NOTE, TICKET, RuleBasedAdapter(), cfg)
    texts = {f.layer: explain(f) for f in d.findings}
    assert "Schlüsselwort" in texts[2] and "Format" in texts[1] and "Zufällig" in texts[3]


def test_shape_has_no_characters():
    assert shape("SN-PF4XK2LM") == "AA-AA9AA9AA" and shape("a!B") == "a*A"


def test_full_flow_propose_approve_then_kept_for_that_customer_only(cfg, tmp_path):
    d = draft(cfg)
    (ph,) = [f.platzhalter for f in d.findings]
    pid, status = propose_not_secret(d, ph, TECH, cfg)
    assert status == "vorgeschlagen"
    reg = SecretRegistry(registry_path(cfg), load_key())
    (p,) = reg.proposals()
    assert p["shape"] == shape(TOKEN) and ph in p["kontext"]
    assert TOKEN not in read_all(tmp_path)                       # the value is stored nowhere
    assert TOKEN not in draft(cfg).redacted_note                 # still redacted until decided
    assert reg.decide(pid, True, LEAD.id)
    d2 = draft(cfg, tid="T-2")
    assert TOKEN in d2.redacted_note and any("kein Geheimnis" in w for w in d2.warnungen)
    assert TOKEN not in draft(cfg, kunde="Kanzlei Roth", tid="T-3").redacted_note   # other customer: redacted


def test_exception_never_overrides_a_keyword(cfg):
    d = draft(cfg)
    pid, _ = propose_not_secret(d, d.findings[0].platzhalter, TECH, cfg)
    SecretRegistry(registry_path(cfg), load_key()).decide(pid, True, LEAD.id)
    d2 = draft(cfg, tid="T-2", note=f"Passwort: {TOKEN}")
    assert TOKEN not in d2.redacted_note


def test_only_heuristic_findings_can_be_proposed(cfg):
    d = run_pipeline("Passwort: Ab3!cdEf9", TICKET, RuleBasedAdapter(), cfg)
    with pytest.raises(WriteBlocked, match="Schicht 3"):
        propose_not_secret(d, d.findings[0].platzhalter, TECH, cfg)


def test_proposal_for_a_known_credential_is_refused(cfg):
    # the same value was approved earlier as a labelled credential: it is a secret, full stop
    d0 = draft(cfg, tid="T-0", note=f"Passwort: {TOKEN}")
    approve(d0, {"arbeiten": ["Router geprüft"]}, approver="T", cfg=cfg)
    d = draft(cfg)
    _, status = propose_not_secret(d, d.findings[0].platzhalter, TECH, cfg)
    assert status == "abgelehnt"


def test_heuristic_findings_do_not_become_rotation_debt(cfg):
    approve(draft(cfg), {"arbeiten": ["Drucker getestet"]}, approver="T", cfg=cfg)
    assert SecretRegistry(registry_path(cfg), load_key()).debts() == []


def test_cli_decide_needs_team_lead(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "logs" / "audit.jsonl"))
    d = draft(cfg)
    pid, _ = propose_not_secret(d, d.findings[0].platzhalter, TECH, cfg)
    r = CliRunner().invoke(app, ["debt", "proposals"])
    assert r.exit_code == 0 and str(pid) in r.output and TOKEN not in r.output
    assert CliRunner().invoke(app, ["debt", "decide", str(pid), "--erlauben", "--user", "u-mkeller"]).exit_code == 2
    r = CliRunner().invoke(app, ["debt", "decide", str(pid), "--erlauben", "--user", "u-sotto"])
    assert r.exit_code == 0 and "erlaubt" in r.output


def test_four_eyes_lead_cannot_approve_own_proposal(cfg):
    d = draft(cfg)
    pid, _ = propose_not_secret(d, d.findings[0].platzhalter, LEAD, cfg)
    reg = SecretRegistry(registry_path(cfg), load_key())
    with pytest.raises(PermissionError, match="Vier-Augen"):
        reg.decide(pid, True, LEAD.id)
    assert reg.proposals()[0]["status"] == "vorgeschlagen"          # still open for another lead
    assert reg.decide(pid, False, "u-other-lead")
