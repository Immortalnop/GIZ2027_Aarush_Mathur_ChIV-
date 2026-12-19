"""Layer 1: known secret formats.

Each pattern has a name, the secret type it reports and a compiled regex.
If the regex has a named group ``v`` only that group is redacted (e.g. the
value after ``AccountKey=``), otherwise the whole match.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SecretPattern:
    name: str
    typ: str
    regex: re.Pattern
    needs_digit_and_letter: bool = False


def _p(name: str, typ: str, rx: str, flags: int = 0, mixed: bool = False) -> SecretPattern:
    return SecretPattern(name, typ, re.compile(rx, flags), mixed)


PATTERNS: list[SecretPattern] = [
    _p("private_key_block", "PRIVATE_KEY",
       r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)"),
    _p("aws_access_key", "API_KEY", r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA)[0-9A-Z]{16}\b"),
    _p("aws_secret_key", "API_KEY",
       r"(?i)aws_?secret_?access_?key\s*[:=]\s*[\"']?(?P<v>[A-Za-z0-9/+=]{30,})"),
    _p("github_token", "TOKEN", r"\b(?:gh[pousr]_[A-Za-z0-9]{30,255}|github_pat_[A-Za-z0-9_]{22,255})\b"),
    _p("gitlab_token", "TOKEN", r"\bglpat-[A-Za-z0-9_\-]{20,}\b"),
    _p("slack_token", "TOKEN", r"\bxox[abposr]-[A-Za-z0-9\-]{10,}\b"),
    _p("google_api_key", "API_KEY", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    _p("sendgrid_key", "API_KEY", r"\bSG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}\b"),
    _p("npm_token", "TOKEN", r"\bnpm_[A-Za-z0-9]{36}\b"),
    _p("sk_style_key", "API_KEY", r"(?<![A-Za-z0-9])(?:sk|rk)[-_][A-Za-z0-9_\-]{20,}"),
    _p("azure_client_secret", "API_KEY", r"(?<![A-Za-z0-9])[A-Za-z0-9_~.\-]{3}\dQ~[A-Za-z0-9_~.\-]{31,34}(?![A-Za-z0-9])"),
    _p("jwt", "TOKEN", r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    _p("bearer_or_basic", "TOKEN", r"(?i)\b(?:Bearer|Basic)\s+(?P<v>[A-Za-z0-9._~+/=\-]{16,})"),
    _p("conn_string_key", "CONNECTION_STRING",
       r"(?i)\b(?:AccountKey|SharedAccessKey|SharedAccessSignature|SharedSecret|ClientSecret|Client_Secret)\s*=\s*(?P<v>[^;\s\"'<>]+)"),
    _p("sas_signature", "CONNECTION_STRING", r"(?i)[?&;]sig=(?P<v>[^&;\s\"'<>]+)"),
    _p("conn_string_password", "PASSWORT", r"(?i)(?<![A-Za-z])(?:Password|Pwd|Passwort)\s*=\s*(?P<v>[^;\s\"'<>]+)"),
    _p("url_credentials", "PASSWORT", r"\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s:/@]+:(?P<v>[^\s@/]+)@"),
    _p("otpauth_secret", "RECOVERY_KEY", r"(?i)[?&]secret=(?P<v>[A-Z2-7=]{10,})"),
    _p("bitlocker_recovery", "RECOVERY_KEY", r"(?<!\d)\d{6}(?:[- ]\d{6}){7}(?!\d)"),
    _p("windows_product_key", "LIZENZSCHLUESSEL", r"\b[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}\b", mixed=True),
]


def find_format_spans(text: str) -> list[tuple[int, int, str, str]]:
    """Return (start, end, typ, pattern_name) for every layer-1 hit."""
    out: list[tuple[int, int, str, str]] = []
    for sp in PATTERNS:
        for m in sp.regex.finditer(text):
            if "v" in sp.regex.groupindex and m.group("v") is not None:
                s, e = m.span("v")
            else:
                s, e = m.span()
            if e <= s:
                continue
            val = text[s:e]
            if sp.needs_digit_and_letter and not (any(c.isdigit() for c in val) and any(c.isalpha() for c in val)):
                continue
            out.append((s, e, sp.typ, sp.name))
    return out
