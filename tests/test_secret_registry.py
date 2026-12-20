"""Credential reuse across customers (item 12) and the secret-debt register (item 13)."""
from __future__ import annotations


from typer.testing import CliRunner

from techdoc.adapters import RuleBasedAdapter
from techdoc.cli import app
from techdoc.pipeline import approve, run_pipeline
from techdoc.secret_registry import SecretRegistry, keyed_fp, load_key, registry_path

from conftest import read_all

PW = "Rk7#vQm2!pLx"       # invented
EDIT = {"arbeiten": ["Router geprüft"]}


def draft(cfg, kunde, tid, note=f"Router geprüft. Admin-Passwort: {PW}"):
    return run_pipeline(note, {"ticket_id": tid, "kunde": kunde}, RuleBasedAdapter(), cfg)


def test_reuse_at_another_customer_is_flagged(cfg):
    d1 = draft(cfg, "Bäckerei Hahn", "T-1")
    assert not any("anderen Kunden" in w for w in d1.warnungen)
    approve(d1, EDIT, approver="T", cfg=cfg)
    d2 = draft(cfg, "Kanzlei Roth", "T-2")
    assert any("1 anderen Kunden" in w for w in d2.warnungen)
    assert any("bei allen betroffenen Kunden ändern" in e.text for e in d2.bericht.folgeaufgaben)


def test_same_customer_again_is_not_reuse(cfg):
    approve(draft(cfg, "Bäckerei Hahn", "T-1"), EDIT, approver="T", cfg=cfg)
    d = draft(cfg, "bäckerei  HAHN", "T-3")             # same customer, written differently
    assert not any("anderen Kunden" in w for w in d.warnungen)


def test_drafts_alone_do_not_register(cfg):
    draft(cfg, "A", "T-1")
    assert not any("anderen Kunden" in w for w in draft(cfg, "B", "T-2").warnungen)
    assert not registry_path(cfg).exists()                # reading never creates the file


def test_register_holds_no_values_and_no_names(cfg, tmp_path):
    approve(draft(cfg, "Bäckerei Hahn", "T-1"), EDIT, approver="T", cfg=cfg)
    raw = registry_path(cfg).read_bytes().decode("utf-8", "replace")
    assert PW not in raw and "Hahn" not in raw and "T-1" in raw
    assert PW not in read_all(tmp_path)


def test_fingerprint_needs_the_key(monkeypatch):
    assert keyed_fp(b"k" * 32, PW) != keyed_fp(b"j" * 32, PW)
    assert keyed_fp(b"k" * 32, PW) == keyed_fp(b"k" * 32, f"„{PW}“.")   # quotes/punctuation do not matter
    monkeypatch.setenv("TECHDOC_FINGERPRINT_KEY", "short")
    assert load_key() is None                               # too short: feature off, no weak key


def test_debt_register_and_rotation(cfg):
    approve(draft(cfg, "Bäckerei Hahn", "T-1"), EDIT, approver="T", cfg=cfg)
    approve(draft(cfg, "Kanzlei Roth", "T-2"), EDIT, approver="T", cfg=cfg)
    reg = SecretRegistry(registry_path(cfg), load_key())
    rows = reg.debts()
    assert len(rows) == 2 and all(r["andere_kunden"] == 1 for r in rows)
    assert reg.summary() == {"offen": 2, "aelter_30_tage": 0, "ueber_kunden_wiederverwendet": 2}
    assert reg.resolve(rows[0]["id"], "u-sotto") == 1
    assert len(reg.debts()) == 1 and len(reg.debts(include_rotated=True)) == 2
    # the "rotated" password shows up again at the same customer: it was not changed
    d = draft(cfg, "Bäckerei Hahn", "T-9")
    assert any("als rotiert gemeldet" in w for w in d.warnungen)


def test_described_secrets_are_not_fingerprinted(cfg):
    d = draft(cfg, "A", "T-1", note="Kennwort ist der Firmenname rückwärts plus 1987")
    assert d._ctx.keyed == {}


def test_cli_debt(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "logs" / "audit.jsonl"))
    monkeypatch.setenv("TECHDOC_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("TECHDOC_DYNAMICS_MODE", "file")
    monkeypatch.delenv("TECHDOC_USER", raising=False)
    approve(draft(cfg, "A", "T-1"), EDIT, approver="T", cfg=cfg)
    r = CliRunner().invoke(app, ["debt", "list"])
    assert r.exit_code == 0 and "Offen: 1" in r.output and PW not in r.output
    nr = SecretRegistry(registry_path(cfg), load_key()).debts()[0]["id"]
    r = CliRunner().invoke(app, ["debt", "resolve", str(nr), "--user", "u-mkeller"])
    assert r.exit_code == 2 and "keine Vorschläge" in r.output         # technician: no review right
    r = CliRunner().invoke(app, ["debt", "resolve", str(nr), "--user", "u-sotto"])
    assert r.exit_code == 0 and "rotiert" in r.output
    monkeypatch.delenv("TECHDOC_FINGERPRINT_KEY")
    r = CliRunner().invoke(app, ["debt", "list"])
    assert r.exit_code == 2 and "nicht gesetzt" in r.output
