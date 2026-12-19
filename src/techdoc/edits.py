"""Turn a technician's edits (UI table, CLI YAML, API dict) into a clean report.

One place for three jobs:

1. Section names. "Arbeiten", "arbeit", "Änderungen", "Todo", "Arbieten" (typo) are mapped to the
   three real sections. A name we cannot identify is not dropped: its lines are kept as
   "nicht zugeordnet" (unassigned), flagged to the technician and written into the payload's
   meta block, unless a name or a line looks like a secret, which blocks the write instead.
2. Shapes. Empty lines are skipped; a single string counts as one line (never split into letters);
   numbers become text; anything else (lists, true/false, objects without "text") is reported.
3. Provenance. An unchanged line keeps its source ("quelle") and origin ("herkunft"); a changed or
   new line is marked as written by the technician. UI rows are matched by their original row id,
   so deleting a row never shifts the sources of the rows below it.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz, process

from .models import SECTIONS, Bericht, Eintrag, Herkunft

HEADER_KEYS = {"ticketid", "kunde", "techniker"}          # locked to the ticket, silently ignored

_ALIASES: dict[str, tuple[str, ...]] = {
    "arbeiten": ("arbeiten", "arbeit", "taetigkeiten", "taetigkeit", "durchgefuehrtearbeiten", "durchgefuehrt",
                 "massnahmen", "massnahme", "erledigt", "work", "workdone", "worklog", "activities", "tasksdone"),
    "aenderungen": ("aenderungen", "aenderung", "anderungen", "anderung", "changes", "change", "modifikationen",
                    "konfigurationsaenderungen", "geaendert"),
    "folgeaufgaben": ("folgeaufgaben", "folgeaufgabe", "folgeaktionen", "todo", "todos", "offen", "offenepunkte",
                      "offenepunkt", "nachbereitung", "followup", "followups", "nextsteps", "naechsteschritte",
                      "aufgaben", "aufgabe", "pending"),
}
_ALIAS_TO_SECTION = {a: s for s, aliases in _ALIASES.items() for a in aliases}
_FUZZY_MIN = 85


def _norm(name: str) -> str:
    n = name.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        n = n.replace(a, b)
    return re.sub(r"[^a-z]", "", n)


def map_section(name: Any) -> str | None:
    """Return the section a free-form name means, or None if we cannot tell."""
    if not isinstance(name, str):
        return None
    n = _norm(name)
    if len(n) < 3:
        return None
    if n in _ALIAS_TO_SECTION:
        return _ALIAS_TO_SECTION[n]
    # "arbeitenvorort", "aenderungenamswitch": starts with a full section word
    for alias, sec in sorted(_ALIAS_TO_SECTION.items(), key=lambda x: -len(x[0])):
        if len(alias) >= 6 and n.startswith(alias):
            return sec
    best = process.extractOne(n, list(_ALIAS_TO_SECTION), scorer=fuzz.ratio)
    if best and best[1] >= _FUZZY_MIN:
        return _ALIAS_TO_SECTION[best[0]]
    return None


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and not v.strip())


def _clean_text(v: Any) -> str:
    return " ".join(str(v).split())


@dataclass
class ParsedEdit:
    bericht: Bericht
    hinweise: list[str] = field(default_factory=list)          # shown to the technician
    nicht_zugeordnet: list[dict[str, str]] = field(default_factory=list)   # {"abschnitt", "text"}
    fehler: list[str] = field(default_factory=list)            # block the write
    namen: list[str] = field(default_factory=list)             # every section name used, for the secret scan


def _items(value: Any, label: str, fehler: list[str]) -> list[tuple[str, str | None]]:
    """(text, quelle or None) for every usable line of one section value."""
    if _blank(value):
        return []
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        value = [value]                                       # one line, never split into letters
    if not isinstance(value, (list, tuple)):
        fehler.append(f"{label}: erwartet eine Liste von Einträgen, nicht {type(value).__name__}")
        return []
    out: list[tuple[str, str | None]] = []
    for i, item in enumerate(value, 1):
        if _blank(item):
            continue
        if isinstance(item, bool):
            fehler.append(f"{label} Eintrag {i}: ungültiger Wert (wahr/falsch)")
        elif isinstance(item, (str, int, float)):
            out.append((_clean_text(item), None))
        elif isinstance(item, dict):
            text = item.get("text", item.get("Eintrag"))
            if _blank(text) or isinstance(text, (bool, dict, list)):
                if not _blank(text):
                    fehler.append(f"{label} Eintrag {i}: 'text' muss Text sein")
                continue
            quelle = item.get("quelle", item.get("Beleg"))
            out.append((_clean_text(text), _clean_text(quelle) if isinstance(quelle, (str, int, float)) else None))
        else:
            fehler.append(f"{label} Eintrag {i}: ungültiges Format ({type(item).__name__})")
    return [(t, q) for t, q in out if t]


def _with_provenance(text: str, quelle: str | None, draft: Bericht) -> Eintrag:
    """Keep source and origin of a line the technician did not change."""
    for s in SECTIONS:
        for e in draft.section(s):
            if e.text == text:
                return e.model_copy()
    return Eintrag(text=text, quelle=quelle or "", herkunft=Herkunft.TECHNIK)


def parse_edit(edited: dict[str, Any], draft: Bericht) -> ParsedEdit:
    """Build a report from a free-form dict of section name -> lines."""
    b = draft.model_copy(deep=True)
    for s in SECTIONS:
        setattr(b, s, [])
    res = ParsedEdit(bericht=b)
    if not isinstance(edited, dict):
        res.fehler.append("Bearbeitung muss eine Zuordnung Abschnitt → Einträge sein")
        return res
    unknown_no = 0
    for key, value in edited.items():
        name = str(key)
        res.namen.append(name)
        if _norm(name) in HEADER_KEYS:
            continue
        sec = map_section(name)
        if sec is not None:
            label = name if name in SECTIONS else sec
            for text, quelle in _items(value, label, res.fehler):
                b.section(sec).append(_with_provenance(text, quelle, draft))
            if name not in SECTIONS and _norm(name) != sec:
                res.hinweise.append(f"Abschnitt „{name.strip()}“ als „{sec}“ übernommen")
            continue
        unknown_no += 1
        lines = _items(value, f"Nicht zugeordneter Abschnitt Nr. {unknown_no}", res.fehler)
        for text, _ in lines:
            res.nicht_zugeordnet.append({"abschnitt": name.strip(), "text": text})
        if lines:
            res.hinweise.append(f"Abschnitt „{name.strip()}“ nicht erkannt: {len(lines)} Eintrag/Einträge als "
                                "„nicht zugeordnet“ vermerkt – bitte prüfen")
    return res


def rows_to_entries(rows: list[dict[str, Any]], original: list[Eintrag]) -> list[Eintrag]:
    """UI table rows -> entries. Rows carry "_id", the entry's original position (empty for new rows)."""
    out: list[Eintrag] = []
    for row in rows:
        raw = row.get("Eintrag")
        text = "" if _blank(raw) else _clean_text(raw)
        if not text:
            continue
        rid = row.get("_id")
        orig = None
        if not _blank(rid):
            try:
                i = int(rid)
            except (TypeError, ValueError):
                i = -1
            if 0 <= i < len(original):
                orig = original[i]
        if orig is not None and orig.text == text:
            out.append(orig.model_copy())
        else:
            # edited line keeps its evidence; a new line has none
            out.append(Eintrag(text=text, quelle=orig.quelle if orig else "", herkunft=Herkunft.TECHNIK))
    return out
