"""Layer 3: random-looking tokens, with an allowlist against over-redaction.

Technical documentation is full of things that look random but must stay:
serial numbers, MAC/IP addresses, hostnames, GUIDs, KB numbers, file paths,
version strings. They are allow-listed here. Layers 1 and 2 still win over the
allowlist (a password that happens to look like a hostname is still caught
there when a keyword or format points at it).
"""
from __future__ import annotations

import math
import re
from collections import Counter

_ALLOW = [re.compile(p, re.IGNORECASE) for p in (
    r"^\[(?:GEHEIMNIS|PERSON|EMAIL|TELEFON)[:_][A-Z_]*\d+\]$",                      # our placeholders
    r"^(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?::\d{1,5})?$",                          # IPv4 / CIDR / port
    r"^[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?:/\d{1,3})?$",                          # IPv6
    r"^(?:[0-9a-f]{2}[:\-]){5}[0-9a-f]{2}$",                                         # MAC
    r"^[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}$",                                      # Cisco MAC
    r"^\{?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}?$",          # GUID
    r"^[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+$",                                            # e-mail
    r"^(?:https?|ftp|smb|ldaps?|rdp)://[^\s@]+$",                                    # URL without credentials
    r"^(?=.*[A-Za-z])[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.(?:local|lan|intern|internal|corp|home|arpa|de|com|net|org|eu|at|ch|io|cloud|microsoft|windows|azure|office)$",  # FQDN
    r"^(?:\\\\|[a-z]:\\|\.{0,2}/)[^\s]+$",                                           # paths
    r"^[^\s]*[\\/][^\s]*\.[a-z0-9]{2,5}$",                                           # path ending in a file
    r"^[\w\-. ]+\.(?:xlsx?|docx?|pptx?|pdf|txt|csv|json|log|zip|7z|msi|exe|ps1|bat|cmd|cfg|conf|ini|xml|ya?ml|bak|vhdx?|iso|png|jpe?g|rdp|lic)$",
    r"^v?\d+(?:\.\d+){1,4}(?:[-+._]?[a-z0-9]+)?$",                                    # versions
    r"^\d{1,2}[.:]\d{2}(?:[.:]\d{2})?(?:-\d{1,2}[.:]\d{2})?(?:uhr|h)?$",             # times
    r"^\d{1,4}[./\-]\d{1,2}[./\-]\d{1,4}$",                                          # dates
    r"^kb\d{6,8}$",                                                                  # Windows KB
    r"^(?:cve|ms)-\d{2,4}-\d{2,6}$",
    r"^[a-z]{1,6}-\d{3,}(?:-\d+)*$",                                                 # ticket / asset ids
    r"^\+?[\d][\d\s/\-()]{6,}$",                                                     # phone numbers
)]

_SERIAL_CONTEXT = re.compile(
    r"(?i)(?:\bsn|s/n|seriennr\.?|seriennummer|serial(?:\s*no\.?)?|service\s*tag|asset(?:-?tag)?|"
    r"inventar(?:-?nr\.?|nummer)?|artikel(?:-?nr\.?|nummer)|art\.-?nr\.?|modell|model|typ|mac|ip|imei|"
    r"hostname|host|kb|lizenzname|sku|part\s*no\.?|p/n|teilenummer|bestellnr\.?|rechnungsnr\.?|auftragsnr\.?|ticket)"
    r"[\s:#.=]*$"
)

_SPLIT = re.compile(r"[\-_./\\:@]")
_STRIP_L = "\"'„“‚‘»«`([{<"
_STRIP_R = "\"'“”‘’«»`)]}>.,;:"


def is_allowlisted(token: str) -> bool:
    t = token.strip()
    return any(p.match(t) for p in _ALLOW)


def shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in Counter(s).values())


def _classes(s: str) -> int:
    return sum((any(c.islower() for c in s), any(c.isupper() for c in s),
                any(c.isdigit() for c in s), any(not c.isalnum() for c in s)))


def _transitions(s: str) -> int:
    def cls(c: str) -> int:
        return 0 if c.islower() else 1 if c.isupper() else 2 if c.isdigit() else 3
    return sum(1 for a, b in zip(s, s[1:]) if cls(a) != cls(b))


def _structured(core: str) -> bool:
    """True if every segment is a word, a number, or a short model-number-like piece."""
    parts = [p for p in _SPLIT.split(core) if p]
    if len(parts) < 2:
        return False
    for p in parts:
        if p.isalpha() or p.isdigit():
            continue
        if len(p) <= 6 and p.isalnum():
            continue
        return False
    return True


def looks_random(core: str, min_len: int = 16) -> bool:
    if is_allowlisted(core):
        return False
    has_d = any(c.isdigit() for c in core)
    has_a = any(c.isalpha() for c in core)
    if not (has_d and has_a):
        return False
    if len(core) >= min_len:
        if _structured(core):
            return False
        return shannon_entropy(core) >= 3.3
    if len(core) >= 12:
        special = any(c in "!#$%&*+=?@^~§€|" for c in core)
        return special and _classes(core) >= 3 and shannon_entropy(core) >= 3.0 and _transitions(core) >= 4
    return False


def find_entropy_spans(text: str, min_len: int = 16) -> list[tuple[int, int, str, str]]:
    out: list[tuple[int, int, str, str]] = []
    for m in re.finditer(r"\S+", text):
        tok = m.group(0)
        if "[GEHEIMNIS:" in tok:
            continue
        lstrip = len(tok) - len(tok.lstrip(_STRIP_L))
        core = tok[lstrip:].rstrip(_STRIP_R)
        if len(core) < 12:
            continue
        before = text[max(0, m.start() - 30) : m.start()]
        if _SERIAL_CONTEXT.search(before):
            continue
        if looks_random(core, min_len):
            s = m.start() + lstrip
            out.append((s, s + len(core), "HOCH_ENTROPIE", "entropy"))
    return out
