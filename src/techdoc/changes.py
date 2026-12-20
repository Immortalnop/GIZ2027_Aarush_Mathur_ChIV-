"""Suggest Änderungen from Arbeiten.

The model's weakest section is "Änderungen" (F1 0.53 for qwen3:8b): it describes a lasting
change under "Arbeiten" and forgets to list it again. A technician would then have to notice
the gap. This step closes it without another model call:

- an Arbeiten entry whose verb is a lasting change (replaced, installed, updated, configured,
  deleted, reset) and that is not negated ("Update konnte nicht installiert werden"),
- for which "Änderungen" has no similar entry yet,

is copied into "Änderungen" with origin ``vorschlag`` and the same source. It is a suggestion:
the approval screen shows it as such, and the technician keeps or deletes it. Restarts,
orders, repairs and backups are not lasting changes and are never suggested.
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from .grounding import _actions
from .models import Bericht, Eintrag, Herkunft

LASTING = {"ersetzen", "installieren", "aktualisieren", "konfigurieren", "loeschen", "zuruecksetzen"}
SIMILAR = 70          # token_set_ratio: an Änderung this close already covers the entry
_NEGATED = re.compile(r"(?i)\b(?:nicht|kein(?:e|en|er)?|fehlgeschlagen|abgebrochen|gescheitert|nur\s+geprüft|"
                      r"vorbereitet|geplant|angeboten|empfohlen|soll|sollte|muss|müssen)\b")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.]", " ", s.lower())).strip()


# "Konto entsperrt", "BitLocker damit entsperrt": unlocking restores access, it changes nothing lasting
_UNLOCK_ONLY = re.compile(r"(?i)entsperr")
_RESET = re.compile(r"(?i)zurückgesetzt|zurueckgesetzt|zurücksetz|\breset")


def is_lasting_change(text: str) -> bool:
    acts = _actions(text) & LASTING
    if acts == {"zuruecksetzen"} and _UNLOCK_ONLY.search(text) and not _RESET.search(text):
        return False
    return bool(acts) and not _NEGATED.search(text)


def suggest(bericht: Bericht) -> int:
    """Add suggestions to bericht.aenderungen in place; return how many were added."""
    existing = list(bericht.aenderungen)
    added = 0
    for e in bericht.arbeiten:
        if e.herkunft == Herkunft.SYSTEM or not is_lasting_change(e.text):
            continue
        n = _norm(e.text)
        if any(fuzz.token_set_ratio(n, _norm(a.text)) >= SIMILAR or (e.quelle and a.quelle == e.quelle)
               for a in existing):
            continue
        s = Eintrag(text=e.text, quelle=e.quelle, herkunft=Herkunft.VORSCHLAG)
        bericht.aenderungen.append(s)
        existing.append(s)
        added += 1
    return added
