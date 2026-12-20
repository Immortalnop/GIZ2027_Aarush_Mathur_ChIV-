"""Drift monitoring from the audit log (item 18).

The audit log holds counts per approved report (no content). Compared week against the
weeks before, they show when something changes in practice before anyone complains:

- edit rate up                 the model's drafts fit worse (new note style, model update)
- unsupported entries up       more invented content removed by grounding
- reports with secrets         a sudden drop can mean the guardrail went blind;
                               a rise, a new habit of pasting credentials
- queued deliveries up         Dynamics throttling or outages
- canary failures              the self-test failed in this window

Aggregates only, never per person: the approver is deliberately not part of any metric
(works agreement and AI Act Annex III 4(b), see docs/compliance/).
A change is flagged only with enough reports on both sides and a clear statistical
difference (two-proportion z-test, |z| >= 3), so a quiet week does not cry wolf.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MIN_REPORTS = 10
Z_ALERT = 3.0

# metric -> (label, per-report boolean, direction that is bad: +1 up, -1 down, 0 both)
METRICS: dict[str, tuple[str, Any, int]] = {
    "edits": ("Berichte mit Bearbeitungsquote > 30 %", lambda r: (r.get("edit_rate") or 0) > 0.3, +1),
    "unsupported": ("Berichte mit entfernten, nicht belegten Einträgen", lambda r: (r.get("removed_unsupported") or 0) > 0, +1),
    "secrets": ("Berichte mit Geheimnis in der Notiz", lambda r: (r.get("secrets_redacted") or 0) > 0, 0),
    "queued": ("Berichte erst über die Warteschlange zugestellt", lambda r: r.get("status") == "in_warteschlange", +1),
    "fallback": ("Berichte vom Regel-Fallback statt vom Modell", lambda r: "(Fallback)" in str(r.get("adapter", "")), +1),
}


def read_audit(path: str | Path) -> list[dict[str, Any]]:
    rows = []
    p = Path(path)
    if not p.exists():
        return rows
    for line in p.read_text("utf-8").splitlines():
        try:
            r = json.loads(line)
            r["_ts"] = datetime.fromisoformat(r["ts"])
        except (ValueError, KeyError, TypeError):
            continue
        rows.append(r)
    return rows


def _z(p1: float, n1: int, p2: float, n2: int) -> float:
    p = (p1 * n1 + p2 * n2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 0.0 if p1 == p2 else math.copysign(float("inf"), p1 - p2)
    return (p1 - p2) / se


@dataclass
class Drift:
    metric: str
    label: str
    now: float
    before: float
    n_now: int
    n_before: int
    z: float
    alert: bool

    def text(self) -> str:
        arrow = "↑" if self.now > self.before else "↓" if self.now < self.before else "="
        return (f"{self.label}: {self.now:.0%} (letzte Woche, n={self.n_now}) gegenüber {self.before:.0%} "
                f"(4 Wochen davor, n={self.n_before}) {arrow}" + ("  ← auffällig" if self.alert else ""))


def analyse(rows: list[dict[str, Any]], now: datetime | None = None, days: int = 7,
            baseline_days: int = 28) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    cur_from = now - timedelta(days=days)
    base_from = cur_from - timedelta(days=baseline_days)
    reports = [r for r in rows if "event" not in r]
    cur = [r for r in reports if cur_from <= r["_ts"] <= now]
    base = [r for r in reports if base_from <= r["_ts"] < cur_from]
    out: dict[str, Any] = {"berichte_jetzt": len(cur), "berichte_vorher": len(base), "drift": [], "hinweise": []}
    canary_fail = [r for r in rows if r.get("event") == "canary" and not r.get("ok") and r["_ts"] >= cur_from]
    if canary_fail:
        out["hinweise"].append(f"Geheimnisfilter-Selbsttest {len(canary_fail)}× fehlgeschlagen in diesem Zeitraum")
    if len(cur) < MIN_REPORTS or len(base) < MIN_REPORTS:
        out["hinweise"].append(f"Zu wenige Berichte für einen Vergleich (mindestens {MIN_REPORTS} je Zeitraum)")
        return out
    for key, (label, pred, bad) in METRICS.items():
        p1 = sum(1 for r in cur if pred(r)) / len(cur)
        p2 = sum(1 for r in base if pred(r)) / len(base)
        z = _z(p1, len(cur), p2, len(base))
        alert = abs(z) >= Z_ALERT and (bad == 0 or math.copysign(1, z) == bad)
        out["drift"].append(Drift(key, label, p1, p2, len(cur), len(base), round(z, 2), alert))
    return out
