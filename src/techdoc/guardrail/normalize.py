"""Text normalisation that runs before every scan.

It closes the usual evasion tricks before any detector looks at the text:
- Unicode NFKC (full-width letters, ligatures, non-breaking spaces)
- zero-width characters and soft hyphens removed
- Cyrillic / Greek look-alike letters mapped to Latin
- letter-spaced words joined ("S o m m e r 2 0 2 6" -> "Sommer2026")
- line endings unified to "\\n"; HTML line breaks (<br>, <br/>) become "\\n"
- escaped Latin-1 letters left over from JSON/e-mail exports ("unerl\\u00e4sslich") decoded

The *normalised* text is what the rest of the pipeline works with, so the
positions reported by the scanner always refer to it.
"""
from __future__ import annotations

import re
import unicodedata

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad\u180e\u034f"), None)

_HOMOGLYPHS = str.maketrans({
    # Cyrillic lower
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "ӏ": "l", "ԛ": "q", "ԝ": "w", "һ": "h", "ь": "b",
    # Cyrillic upper
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "У": "Y", "І": "I", "Ј": "J", "Ѕ": "S", "Ԁ": "D",
    # Greek
    "ο": "o", "α": "a", "ν": "v", "ρ": "p", "ι": "i", "κ": "k", "τ": "t", "υ": "u",
    "Ο": "O", "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K",
    "Μ": "M", "Ν": "N", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
    # hyphens that look like "-" (U+2010 hyphen, U+2011 non-breaking, U+2012 figure dash, minus
    # signs); en/em dashes stay, they separate prose. Without this "403‑Fehlermeldung" reads as
    # one random token and "Admin‑Passwort" is not seen as a compound.
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2043": "-", "\u2212": "-", "\ufe63": "-", "\uff0d": "-",
})

# five or more single non-space characters separated by single spaces
_LETTER_SPACED = re.compile(r"(?<!\S)((?:\S )(?:\S ){3,}\S)(?!\S)")


_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
# only \u00c0-\u00ff (À-ÿ incl. ä ö ü ß): wide enough for German text, too narrow to turn a
# Windows path like C:\users\u1234 into something else
_LATIN1_ESCAPE = re.compile(r"\\u00([c-fC-F][0-9a-fA-F])")


def _join_spaced(m: re.Match) -> str:
    return m.group(1).replace(" ", "")


def normalize(text: str) -> str:
    if not text:
        return ""
    if not isinstance(text, str):
        text = str(text)
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = _BR.sub("\n", t)
    t = _LATIN1_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), t)
    t = unicodedata.normalize("NFKC", t)
    t = t.translate(_INVISIBLE)
    t = t.translate(_HOMOGLYPHS)
    t = _LETTER_SPACED.sub(_join_spaced, t)
    return t
