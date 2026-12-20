"""Guardrail canary self-test (item 14)."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from techdoc import canary
from techdoc.adapters import RuleBasedAdapter
from techdoc.cli import app
from techdoc.pipeline import GuardrailSelfTestFailed, run_pipeline


@pytest.fixture(autouse=True)
def _fresh():
    canary.reset()
    yield
    canary.reset()


def test_passes_with_fresh_random_values():
    a, b = canary.build(), canary.build()
    assert a[0] != b[0]                                         # new values every time
    for _ in range(200):
        assert canary.run({}).ok


def test_broken_guardrail_blocks_drafting_and_is_audited(cfg, tmp_path, monkeypatch):
    real = canary.build

    def with_undetectable():
        cs, ds = real()
        return cs + [("unerkennbar", "Kennwort: siehe oben, sonnenblume", "sonnenblume")], ds
    monkeypatch.setattr(canary, "build", with_undetectable)
    with pytest.raises(GuardrailSelfTestFailed, match="unerkennbar"):
        run_pipeline("Drucker getestet", {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg)
    line = json.loads((tmp_path / "logs" / "audit.jsonl").read_text("utf-8").splitlines()[-1])
    assert line["event"] == "canary" and not line["ok"] and line["failed"] == ["unerkennbar"]
    assert "sonnenblume" not in (tmp_path / "logs" / "audit.jsonl").read_text("utf-8")   # names, never values
    # fixed: the next check (interval passed) recovers and drafting works again
    monkeypatch.setattr(canary, "build", real)
    cfg["guardrail"]["canary_interval_s"] = 0
    assert run_pipeline("Drucker getestet", {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg).bericht


def test_misconfiguration_is_caught():
    # an absurd entropy threshold disables layer 3 for long tokens; the canary must notice something
    r = canary.run({"guardrail": {"entropy_min_len": 10_000}})
    assert not r.ok and "ohne_label" in r.failed


def test_runs_once_per_interval(cfg, monkeypatch):
    calls = []
    real = canary.run
    monkeypatch.setattr(canary, "run", lambda c=None: (calls.append(1), real(c))[1])
    for _ in range(3):
        run_pipeline("Drucker getestet", {"ticket_id": "T-1"}, RuleBasedAdapter(), cfg)
    assert len(calls) == 1


def test_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    r = CliRunner().invoke(app, ["canary"])
    assert r.exit_code == 0 and "bestanden" in r.output
    assert json.loads((tmp_path / "audit.jsonl").read_text("utf-8"))["ok"] is True
