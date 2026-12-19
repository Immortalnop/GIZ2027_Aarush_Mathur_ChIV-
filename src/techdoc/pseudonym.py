"""DSGVO data minimisation for the cloud adapter.

Secrets are always removed by the guardrail. Personal data (names, e-mail
addresses, phone numbers) is only *masked* when text leaves the premises,
and mapped back after the response so the report stays complete.
"""
from __future__ import annotations

import re
from typing import Any

_NAME = re.compile(r"(?i)\b(?:herr|frau|hr\.|fr\.|dr\.)\s+(?:dr\.\s+)?([A-ZÄÖÜa-zäöüß][\wäöüÄÖÜß\-]+)")
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
_PHONE = re.compile(r"(?<![\w.:])(?:\+49|0049|0)[\s/\-()]*\d{2,5}[\s/\-()]*\d{3,}(?:[\s\-]\d{1,6})*(?![\w.:])")


class Pseudonymizer:
    def __init__(self) -> None:
        self.forward: dict[str, str] = {}
        self.counts: dict[str, int] = {}

    def _token(self, kind: str, value: str) -> str:
        key = value.strip()
        for tok, val in self.forward.items():
            if val.lower() == key.lower():
                return tok
        n = self.counts.get(kind, 0) + 1
        self.counts[kind] = n
        tok = f"[{kind}_{n}]"
        self.forward[tok] = key
        return tok

    def add_known(self, *names: str) -> None:
        for n in names:
            if n and len(n.strip()) >= 3:
                self._token("PERSON", n.strip())

    def mask(self, text: str) -> str:
        if not text:
            return text
        t = _EMAIL.sub(lambda m: self._token("EMAIL", m.group(0)), text)
        t = _PHONE.sub(lambda m: self._token("TELEFON", m.group(0)), t)
        t = _NAME.sub(lambda m: m.group(0).replace(m.group(1), self._token("PERSON", m.group(1))), t)
        for tok, val in sorted(self.forward.items(), key=lambda kv: -len(kv[1])):
            if tok.startswith("[PERSON") and len(val) >= 3:
                t = re.sub(rf"(?<![\wäöüß]){re.escape(val)}(?![\wäöüß])", tok, t, flags=re.IGNORECASE)
        return t

    def mask_obj(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: self.mask_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.mask_obj(v) for v in obj]
        return self.mask(obj) if isinstance(obj, str) else obj

    def restore(self, text: str) -> str:
        if not text:
            return text
        for tok, val in self.forward.items():
            text = text.replace(tok, val)
        return text

    def restore_obj(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: self.restore_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.restore_obj(v) for v in obj]
        return self.restore(obj) if isinstance(obj, str) else obj
