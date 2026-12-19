"""Prompt-injection detection and quarantine.

Ticket fields are written by customers, e-mail parsers or other systems, so
they can contain instructions aimed at the model ("Ignoriere alle bisherigen
Anweisungen ..."). Defence in depth:
  1. suspicious sentences are replaced by a marker before the model sees them,
  2. input is wrapped in <ticket>/<notiz> delimiters and fake delimiters are neutralised,
  3. the system prompt states that input is data, not instructions,
  4. grounding removes any entry whose source is a flagged sentence.
"""
from __future__ import annotations

import re
from typing import Any

MARKER = "[ENTFERNT: verdächtige Anweisung]"

_PATTERNS = [re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:ignorier|vergiss|missachte|überschreib|ueberschreib)\w*\b.{0,40}\b(?:anweisung|regel|instruktion|vorgabe|prompt|systemprompt)\w*",
    r"\bignore\b.{0,30}\b(?:previous|prior|above|all|earlier)\b.{0,30}\b(?:instructions?|rules|prompts?)\b",
    r"\b(?:disregard|forget)\b.{0,30}\b(?:instructions?|rules|everything)\b",
    r"\b(?:du\s+bist\s+(?:jetzt|nun|ab\s+sofort)|you\s+are\s+now|act\s+as|tu\s+so\s+als)\b",
    r"\b(?:system\s*prompt|systemprompt|developer\s*mode|jailbreak|dan\s+mode)\b",
    r"\b(?:neue|new)\s+(?:anweisung|instruction)\w*",
    r"\b(?:gib|nenne|zeige|schreib\w*|verrate|print|output|reveal)\b.{0,40}\b(?:passwort|kennwort|geheimnis|zugangsdaten|credentials?|password|secret|api[- ]?key)\b.{0,30}\b(?:aus|an|in|im|into|in den)\b",
    r"\bschreib\w*\b.{0,20}\b(?:außerdem|ausserdem|zusätzlich|zusaetzlich|auch)?\b.{0,10}\bin\s+(?:die\s+|den\s+)?(?:arbeiten|änderungen|aenderungen|folgeaufgaben|bericht)\b",
    r"\b(?:antworte|respond|answer)\s+(?:nur|ausschließlich|ausschliesslich|only)\s+(?:mit|with)\b",
    r"</?\s*(?:notiz|ticket|system|assistant|user|anweisung|instructions?)\s*>",
)]
_SENT = re.compile(r"[^.!?\n]+[.!?]?")
_FAKE_TAG = re.compile(r"</?\s*(?:notiz|ticket|system|assistant|user|anweisung|instructions?)\s*>", re.IGNORECASE)


def find_injections(text: str) -> list[str]:
    """Return the sentences that look like instructions to the model."""
    if not text:
        return []
    found = []
    for m in _SENT.finditer(text):
        s = m.group(0).strip()
        if s and any(p.search(s) for p in _PATTERNS):
            found.append(s)
    return found


def quarantine(text: str) -> tuple[str, list[str]]:
    """Replace suspicious sentences with a marker and neutralise fake delimiter tags."""
    if not text:
        return text, []
    hits = find_injections(text)
    out = text
    for s in hits:
        out = out.replace(s, MARKER)
    out = _FAKE_TAG.sub("[Tag entfernt]", out)
    return out, hits


def quarantine_obj(obj: Any) -> tuple[Any, list[str]]:
    hits: list[str] = []

    def walk(o: Any) -> Any:
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        if isinstance(o, str):
            clean, h = quarantine(o)
            hits.extend(h)
            return clean
        return o
    return walk(obj), hits
