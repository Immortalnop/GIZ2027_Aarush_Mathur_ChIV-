"""Drift monitoring from audit counts (item 18)."""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

from typer.testing import CliRunner

from techdoc.cli import app
from techdoc.drift import analyse, read_audit

NOW = datetime(2027, 3, 1, 12, tzinfo=timezone.utc)


def _rows(n, days_ago_from, days_ago_to, rng, **p):
    out = []
    for _ in range(n):
        ts = NOW - timedelta(days=rng.uniform(days_ago_to, days_ago_from))
        out.append({"ts": ts.isoformat(), "_ts": ts, "approver": rng.choice(["A", "B"]),
                    "edit_rate": 0.5 if rng.random() < p.get("edit", 0.1) else 0.05,
                    "removed_unsupported": int(rng.random() < p.get("unsup", 0.1)),
                    "secrets_redacted": int(rng.random() < p.get("sec", 0.3)), "status": "geschrieben",
                    "adapter": "ollama:qwen3:8b"})
    return out


def test_stable_weeks_raise_no_alert():
    rng = random.Random(1)
    r = analyse(_rows(150, 35, 7, rng) + _rows(40, 7, 0, rng), now=NOW)
    assert not any(d.alert for d in r["drift"])


def test_edit_rate_jump_and_secret_blindness_are_flagged():
    rng = random.Random(2)
    rows = _rows(150, 35, 7, rng) + _rows(40, 7, 0, rng, edit=0.6, sec=0.0)
    alerts = {d.metric for d in analyse(rows, now=NOW)["drift"] if d.alert}
    assert alerts == {"edits", "secrets"}


def test_improvement_is_not_an_alert():
    rng = random.Random(3)
    rows = _rows(150, 35, 7, rng, unsup=0.4) + _rows(40, 7, 0, rng, unsup=0.0)
    assert not any(d.alert for d in analyse(rows, now=NOW)["drift"] if d.metric == "unsupported")


def test_too_few_reports_and_canary_failures():
    rng = random.Random(4)
    rows = _rows(5, 35, 7, rng) + _rows(3, 7, 0, rng)
    rows.append({"ts": NOW.isoformat(), "_ts": NOW, "event": "canary", "ok": False})
    h = analyse(rows, now=NOW)["hinweise"]
    assert any("Zu wenige" in x for x in h) and any("Selbsttest" in x for x in h)


def test_no_per_person_output():
    rng = random.Random(5)
    r = analyse(_rows(150, 35, 7, rng) + _rows(40, 7, 0, rng, edit=0.6), now=NOW)
    assert "approver" not in json.dumps([d.__dict__ for d in r["drift"]]) and "A" not in [d.metric for d in r["drift"]]


def test_cli(tmp_path, monkeypatch):
    rng = random.Random(6)
    now = datetime.now(timezone.utc)
    lines = []
    for i in range(60):
        ts = now - timedelta(days=rng.uniform(8, 30))
        lines.append({"ts": ts.isoformat(), "edit_rate": 0.05, "removed_unsupported": 0, "secrets_redacted": 0})
    for i in range(30):
        ts = now - timedelta(days=rng.uniform(0, 6))
        lines.append({"ts": ts.isoformat(), "edit_rate": 0.6, "removed_unsupported": 0, "secrets_redacted": 0})
    p = tmp_path / "audit.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", "utf-8")
    monkeypatch.setenv("TECHDOC_AUDIT_LOG", str(p))
    assert len(read_audit(p)) == 90
    r = CliRunner().invoke(app, ["drift"])
    assert r.exit_code == 1 and "auffällig" in r.output and "Bearbeitungsquote" in r.output


def test_fallback_metric_matches_the_audit_adapter_string():
    from techdoc.drift import METRICS
    assert METRICS["fallback"][1]({"adapter": "ollama:qwen3:8b -> regelbasiert (Fallback)"})
    assert not METRICS["fallback"][1]({"adapter": "ollama:qwen3:8b"})
