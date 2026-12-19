"""Read text files the way they arrive in practice: UTF-8, UTF-8 with BOM (Windows Notepad),
or Windows-1252 (German Excel / older tools)."""
from __future__ import annotations

from pathlib import Path


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")          # never fails: every byte maps to a character


def read_text_any(path: str | Path) -> str:
    return decode_bytes(Path(path).read_bytes())
