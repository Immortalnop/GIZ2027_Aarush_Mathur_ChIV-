"""Fachjargon glossary (abbreviations used by technicians)."""
from __future__ import annotations

import re
from functools import lru_cache
from importlib import resources

import yaml


@lru_cache(maxsize=1)
def load_glossary() -> dict[str, str]:
    raw = resources.files("techdoc").joinpath("resources/glossary.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or {}
    return {str(k).lower(): str(v) for k, v in data.items()}


@lru_cache(maxsize=1)
def _pattern() -> re.Pattern:
    keys = sorted(load_glossary(), key=len, reverse=True)
    alts = "|".join(re.escape(k) for k in keys)
    return re.compile(rf"(?<![\wäöüÄÖÜß.\-])({alts})(?![\wäöüÄÖÜß\-])", re.IGNORECASE)


# abbreviations that are also ordinary words or ambiguous: only expanded when they end with a dot
_AMBIGUOUS = {"mo", "di", "mi", "do", "ma", "ad", "ap", "eg", "og", "ug", "ok", "pc", "wlan", "vpn", "min", "std", "sek", "kw"}


def expand(text: str) -> str:
    """Expand abbreviations in a technician note (for display text, never for quelle)."""
    g = load_glossary()

    def rep(m: re.Match) -> str:
        k = m.group(1).lower()
        if k in _AMBIGUOUS:
            return m.group(1)
        return g.get(k, m.group(1))
    return _pattern().sub(rep, text)


def hits(text: str) -> dict[str, str]:
    """Abbreviations present in the text, for the LLM prompt."""
    g = load_glossary()
    found = {}
    for m in _pattern().finditer(text or ""):
        k = m.group(1).lower()
        if g[k].lower() != k:
            found[m.group(1)] = g[k]
    return found
