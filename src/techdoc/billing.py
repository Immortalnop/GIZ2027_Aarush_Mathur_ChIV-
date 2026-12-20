"""Unbilled-work detector (item 15).

Field work that nobody bills is lost revenue for the systems house: the technician fixes
the printer the ticket was about, then "nebenbei" sets up a second one, and only the
ticket's scope gets invoiced. This module looks at the approved report and the ticket:

- **Extra work**: an entry with an extra-work cue ("zusätzlich", "nebenbei", "auf Wunsch",
  "bei der Gelegenheit", "dabei gleich" …). A second rule, "entry about a kind of device the
  ticket never mentions", was tried and dropped: on the 12 scenarios 5 of its 6 hints were
  wrong (a switch config restored "vom Backup" is not server work), and hints that cry wolf
  get ignored.
- **Time on site** in minutes, from "09:10 - 09:55", "10:00 bis 12:15", "dauer ca 1,5h",
  "45 min": a structured value for the time entry instead of free text.

It only gives hints: the technician decides. Hints travel with the report (payload field
``techdoc_abrechnung``, in production a Field Service time entry / a new work order).
Rule-based and deterministic; it never sees secret values (it reads the redacted report).
"""
from __future__ import annotations

import re
from typing import Any

from .models import Bericht, Herkunft

_EXTRA = re.compile(
    r"(?i)\b(?:zus[äa]tzlich|nebenbei|au[sß]erdem(?:\s+noch)?|auf\s+wunsch|bei\s+der\s+gelegenheit|"
    r"auch\s+noch|noch\s+kurz|kurz\s+noch|noch\s+schnell|nachtr[äa]glich|extra|ebenfalls\s+noch|gleich\s+mit|"
    r"dabei\s+gleich|gleich\s+noch)\b")

_RANGE = re.compile(r"(?<![\d:.])(\d{1,2})[:.](\d{2})\s*(?:-|–|bis)\s*(\d{1,2})[:.](\d{2})(?![\d:.])")
_HOURS = re.compile(r"(?i)\b(\d+(?:[.,]\d+)?)\s*(?:h|std\.?|stunden?)\b")
_MINUTES = re.compile(r"(?i)\b(\d{1,3})\s*(?:min\.?|minuten)\b")


def minutes_on_site(note: str) -> int | None:
    """Sum of all time ranges; else an explicit duration ("ca 1,5h", "45 min"); else None."""
    total = 0
    found = False
    for h1, m1, h2, m2 in _RANGE.findall(note or ""):
        a, b = int(h1) * 60 + int(m1), int(h2) * 60 + int(m2)
        if 0 <= a < 24 * 60 and 0 < b <= 24 * 60 and b > a:
            total += b - a
            found = True
    if found:
        return total
    h = _HOURS.search(note or "")
    if h:
        return round(float(h.group(1).replace(",", ".")) * 60)
    m = _MINUTES.search(note or "")
    return int(m.group(1)) if m else None


def extra_work(bericht: Bericht) -> list[dict[str, str]]:
    seen: set[str] = set()
    out = []
    for sec in ("arbeiten", "aenderungen"):
        for e in bericht.section(sec):
            if e.herkunft == Herkunft.SYSTEM or e.text in seen:
                continue
            if _EXTRA.search(f"{e.text} {e.quelle or ''}"):
                seen.add(e.text)                  # an entry can be in Arbeiten and Änderungen: one hint
                out.append({"eintrag": e.text, "grund": "zusatz"})
    return out


def assess(bericht: Bericht, note: str) -> dict[str, Any]:
    return {"arbeitszeit_minuten": minutes_on_site(note), "zusatzleistungen": extra_work(bericht)}


def warning_text(h: dict[str, str]) -> str:
    return f"Mögliche Zusatzleistung: „{h['eintrag'][:80]}“ – separat abrechnen oder eigenes Ticket?"
