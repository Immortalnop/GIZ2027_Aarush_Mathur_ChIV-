"""Numbered evidence pieces ("Belege") for the model.

Instead of copying a supporting excerpt word for word into every entry (many output
tokens, and a model can misquote), the model sees the redacted note split into short
numbered pieces and answers with their numbers: ``"belege": ["s2", "s3"]``. The code
then fills ``quelle`` with the exact text, so a source can no longer be paraphrased,
invented or slightly wrong.

    [s1] kd. meldet scanner im EG geht nicht
    [s2] usb kabel getauscht, [s3] twain treiber neu inst. (v3.2)
    [s4] TODO: angebot neue platten, [s5] retention auf 14 tage umstellen

Each line of the note stays one line, with the markers inline, so a piece keeps its line's
context: without it, "[s5] retention … umstellen" alone lost its "TODO:" and qwen3:8b reported
the planned change as done (measured on S04). Pieces are split at line breaks, semicolons, commas, spaced dashes and sentence ends,
but not after common German abbreviations ("Fr.", "inst.", "ca.") or inside numbers.
Ticket text fields get their own pieces (t1, t2 …).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

JOIN = " ... "      # between several cited pieces (ASCII: survives NFKC normalisation); grounding checks each part

_ABBREV = {
    "fr", "hr", "dr", "prof", "ca", "inkl", "exkl", "bzw", "ggf", "evtl", "usw", "etc", "vgl", "tel", "nr",
    "str", "inst", "akt", "neu", "min", "std", "sek", "kd", "kdn", "techn", "abt", "geb", "zb", "z.b", "u.a",
    "d.h", "o.ä", "u.u", "mo", "di", "mi", "do", "sa", "so", "jan", "feb", "mär", "apr", "jun", "jul",
    "aug", "sep", "sept", "okt", "nov", "dez", "v", "vers", "max", "mind", "ext", "int", "gg", "lt",
    "wg", "bzgl", "ggü", "zzgl", "lfd", "vorr", "pos", "art", "kw", "ehem", "eigtl", "allg", "anschl",
}
# split points: ";", ", " (not inside a number like "1, 2"), " - ", sentence end ". " / "! " / "? "
_SPLIT = re.compile(r";\s*|,\s+|\s+[-–—]\s+|(?<=[.!?])\s+")
_TICKET_FIELDS = ("beschreibung", "bemerkung")


@dataclass
class Segments:
    pieces: dict[str, str] = field(default_factory=dict)   # id -> exact text
    lines: list[str] = field(default_factory=list)           # rendered lines, markers inline

    def _numbered(self, prefix: str) -> str:
        return "\n".join(ln for ln in self.lines if ln.startswith(f"[{prefix}"))

    def numbered_note(self) -> str:
        return self._numbered("s")

    def numbered_ticket(self) -> str:
        return self._numbered("t")

    def resolve(self, ids: Any) -> str:
        """Exact text of the cited pieces, in note order; unknown ids are ignored."""
        if isinstance(ids, str):
            ids = re.findall(r"[st]\d+", ids.lower())
        if not isinstance(ids, list):
            return ""
        wanted = {str(i).strip().strip("[]").lower() for i in ids}
        return JOIN.join(v for k, v in self.pieces.items() if k in wanted)


def _ends_with_abbrev(chunk: str) -> bool:
    m = re.search(r"(\S+)\.$", chunk)
    if not m:
        return False
    word = m.group(1).lower().lstrip("(\"'")
    return word in _ABBREV or len(word) == 1 or bool(re.fullmatch(r"[\d.]+", word))


def _strip_span(line: str, a: int, b: int) -> tuple[int, int]:
    while a < b and line[a].isspace():
        a += 1
    while b > a and line[b - 1].isspace():
        b -= 1
    return a, b


def split_line(line: str) -> list[str]:
    """Pieces of one line; every piece is an exact slice of the line."""
    return [line[a:b] for a, b in _spans(line)]


def _spans(line: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in _SPLIT.finditer(line):
        sep = m.group(0)
        a, b = _strip_span(line, pos, m.start())
        if not sep.strip() and _ends_with_abbrev(line[a:b]):
            continue                                   # "Fr. Roth", "inst. (v3.2)": not a sentence end
        if sep.startswith(",") and re.search(r"\d$", line[:m.start()]) and re.match(r",\s+\d", line[m.start():]):
            continue                                   # "Port 1, 2 und 3"
        if b > a:
            spans.append((a, b))
        pos = m.end()
    a, b = _strip_span(line, pos, len(line))
    if b > a:
        spans.append((a, b))
    merged: list[tuple[int, int]] = []
    for a, b in spans:                                 # glue fragments too short to stand alone
        if merged and b - a < 3:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _add_line(seg: Segments, line: str, prefix: str, n: int) -> int:
    """Number the pieces of one line and render it with the markers inline; returns the new count."""
    out, pos = [], 0
    for a, b in _spans(line):
        n += 1
        seg.pieces[f"{prefix}{n}"] = line[a:b]
        if out:
            out.append(line[pos:a])                        # separator (", ", " - ", "; ") stays visible
        out.append(f"[{prefix}{n}] {line[a:b]}")
        pos = b
    if out:
        seg.lines.append("".join(out) + line[pos:].rstrip())
    return n


def build(note: str, ticket: dict[str, Any] | None = None) -> Segments:
    seg = Segments()
    n = 0
    for line in (note or "").splitlines():
        n = _add_line(seg, line, "s", n)
    t = 0
    for key in _TICKET_FIELDS:
        v = (ticket or {}).get(key)
        if isinstance(v, str) and v.strip():
            for line in v.splitlines():
                t = _add_line(seg, line, "t", t)
    return seg
