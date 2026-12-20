"""Briefing before a visit (item 16).

Before driving out, the technician gets one page about the customer from earlier approved
reports: when we were last there and why, which follow-up tasks were left open, what was
changed recently (devices swapped, firewall rules, new accounts), and whether credentials
at this customer still wait to be rotated. No model is involved; everything comes from
reports that already passed the secret checks, plus counts from the secret register.

Prototype source: the mock Dynamics outbox. Production: a Dynamics Web API query for the
account's work orders (``msdyn_workorders?$filter=_msdyn_serviceaccount_value eq …``).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .guardrail.normalize import normalize

RECENT_DAYS = 180


def _same(a: str, b: str) -> bool:
    return " ".join(normalize(a or "").lower().split()) == " ".join(normalize(b or "").lower().split())


@dataclass
class Briefing:
    kunde: str
    einsaetze: list[dict[str, Any]] = field(default_factory=list)       # newest first
    offene_aufgaben: list[dict[str, str]] = field(default_factory=list)
    aenderungen: list[dict[str, str]] = field(default_factory=list)
    geheimnisse: dict[str, Any] = field(default_factory=dict)

    def empty(self) -> bool:
        return not self.einsaetze

    def markdown(self) -> str:
        lines = [f"### Briefing: {self.kunde}"]
        if self.empty():
            return "\n".join(lines + ["", "Keine früheren freigegebenen Berichte zu diesem Kunden."])
        lines += ["", "**Letzte Einsätze**"]
        lines += [f"- {e['datum']} · {e['ticket']} · {e['kurz']}" for e in self.einsaetze[:5]]
        if self.offene_aufgaben:
            lines += ["", "**Offene Folgeaufgaben aus früheren Einsätzen**"]
            lines += [f"- {a['text']} ({a['ticket']})" for a in self.offene_aufgaben[:8]]
        if self.aenderungen:
            lines += ["", f"**Änderungen der letzten {RECENT_DAYS} Tage**"]
            lines += [f"- {a['datum']}: {a['text']}" for a in self.aenderungen[:8]]
        g = self.geheimnisse
        if g.get("offen"):
            lines += ["", f"**Achtung:** {g['offen']} Zugangsdatum/-daten aus früheren Notizen noch nicht rotiert "
                          f"({', '.join(g['typen'])})" + (f", davon {g['wiederverwendet']} auch bei anderen Kunden"
                                                           if g.get("wiederverwendet") else "")
                      + " – vor Ort ändern lassen."]
        return "\n".join(lines)


def _reports(outbox: Path) -> list[dict[str, Any]]:
    """Current reports: outbox/*.json (file mode) and outbox/dynamics/*.json (written via the mock
    server, e.g. in Docker). history/ holds superseded versions and is skipped."""
    out, seen = [], set()
    for d in (outbox, outbox / "dynamics"):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            try:
                r = json.loads(p.read_text("utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if not isinstance(r, dict):
                continue
            key = (r.get("msdyn_name"), (r.get("techdoc_meta") or {}).get("approved_at"))
            if key not in seen:
                seen.add(key)
                out.append(r)
    return out


def build(kunde: str, outbox: str | Path, registry: Any | None = None, *, exclude_ticket: str = "",
          now: datetime | None = None) -> Briefing:
    now = now or datetime.now(timezone.utc)
    b = Briefing(kunde=kunde)
    rows = [r for r in _reports(Path(outbox))
            if _same(r.get("msdyn_serviceaccount_name", ""), kunde) and r.get("msdyn_name") != exclude_ticket]
    rows.sort(key=lambda r: r.get("techdoc_meta", {}).get("approved_at", ""), reverse=True)
    for r in rows:
        when = r.get("techdoc_meta", {}).get("approved_at", "")
        try:
            dt = datetime.fromisoformat(when)
        except ValueError:
            dt = None
        datum = dt.strftime("%d.%m.%Y") if dt else "?"
        rep = r.get("techdoc_bericht", {})
        first = next((e.get("text", "") for e in rep.get("arbeiten", [])), "") or "(keine Arbeiten notiert)"
        b.einsaetze.append({"datum": datum, "ticket": r.get("msdyn_name", ""), "kurz": first[:100]})
        for e in rep.get("folgeaufgaben", []):
            b.offene_aufgaben.append({"text": e.get("text", "")[:140], "ticket": r.get("msdyn_name", "")})
        if dt is None or now - dt <= timedelta(days=RECENT_DAYS):
            for e in rep.get("aenderungen", []):
                b.aenderungen.append({"datum": datum, "text": e.get("text", "")[:140]})
    if registry is not None:
        b.geheimnisse = registry.for_customer(kunde)
    return b
