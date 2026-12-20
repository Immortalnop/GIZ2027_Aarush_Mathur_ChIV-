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
    r"^cid:[\w.\-]+@[0-9a-f]{8}\.[0-9a-f]{8}$",                                         # Outlook inline image
    r"^exten[st]ionattribute\d{1,2}$",                                              # AD extensionAttribute1-15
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


# Nouns that turn a model number into a product name: "TL-R600VPN-Gerät", "TSP143III-Drucker",
# "Elevate360-Plattform", "FlightRadar24-System". Matched inside the word ("Reservierungssystem").
_DEVICE_NOUN = re.compile(
    r"(?i)plattform|ger[äa]e?t|drucker|system|router|switch|server|anwendung|dienst|modul|portal|software|"
    r"firmware|client|controller|kamera|scanner|laptop|notebook|monitor|bildschirm|telefon|firewall|"
    r"speicher|appliance|ausfall|treiber|serie|modell|material|netzwerk|verbindung|konsole|adapter|akku|"
    r"kabel|dockingstation|station|plugin|ger[äa]te"
)
_RUNS = re.compile(r"[A-Za-z]+|\d+")


def _model_like(p: str) -> bool:
    """A model or product name: letters and digits in at most three runs ("R600VPN", "Elevate360")."""
    return p.isalnum() and p.isascii() and len(p) <= 16 and len(_RUNS.findall(p)) <= 3


def _structured(core: str) -> bool:
    """True if every segment is a word, a number, or a short model-number-like piece.

    A longer model piece ("R600VPN", "Elevate360") is accepted only next to a device or
    system noun, so a random token such as "k9Xm2Pq7Lr-Gerät" (many letter/digit runs)
    still counts as random.
    """
    parts = [p for p in _SPLIT.split(core) if p]
    if len(parts) < 2:
        return False
    noun = any(p.isalpha() and len(p) >= 4 and _DEVICE_NOUN.search(p) for p in parts)
    for p in parts:
        if p.isalpha() or p.isdigit():
            continue
        if len(p) <= 6 and p.isalnum():
            continue
        if noun and _model_like(p):
            continue
        return False
    return True


def looks_random(core: str, min_len: int = 16) -> bool:
    if is_allowlisted(core):
        return False
    has_d = any(c.isdigit() for c in core)
    has_a = any(c.isalpha() for c in core)
    if has_a and not has_d and len(core) >= 20 and core.isascii() and core.isalpha():
        # letters only, but case flips like a random string ("scSKpNIxKpTvXEfzynIC…"); CamelCase
        # names ("SharePointOnlineManagementShell") flip far less often
        flips = sum(1 for a, b in zip(core, core[1:]) if a.islower() != b.islower()) / len(core)
        upper_runs = len(re.findall(r"[A-Z]{2,}", core))                         # "CH", "HQS"
        short_lower = len(re.findall(r"(?<![a-z])[a-z]{1,2}(?![a-z])", core))     # "i", "yf"
        random_like = flips >= 0.4 or (flips >= 0.25 and upper_runs >= 2 and short_lower >= 2)
        return random_like and shannon_entropy(core) >= 3.8
    if not (has_d and has_a):
        return False
    if len(core) >= min_len:
        if _structured(core):
            return False
        return shannon_entropy(core) >= 3.3
    if len(core) >= 12:
        special = any(c in "!#$%&*+=?@^~§€|" for c in core)
        return special and _classes(core) >= 3 and shannon_entropy(core) >= 3.0 and _transitions(core) >= 4
    if len(core) >= 8:
        # short, unlabelled, password-shaped: "8bT!q2sN", "K3mpf@2024" (lower + upper + digit +
        # a password symbol, mixed). Prose and ids almost never have all four.
        # trailing "!"/"?" is sentence punctuation ("Office365!"); "Ticket#4711" has only 3 changes
        inner = core.rstrip("!?")
        special = any(c in "!#$%&*+=?@^~§€|" for c in inner)
        return len(inner) >= 8 and special and _classes(inner) == 4 and _transitions(inner) >= 4
    return False


def find_entropy_spans(text: str, min_len: int = 16) -> list[tuple[int, int, str, str]]:
    out: list[tuple[int, int, str, str]] = []
    for m in re.finditer(r"\S+", text):
        tok = m.group(0)
        if "[GEHEIMNIS:" in tok:
            continue
        lstrip = len(tok) - len(tok.lstrip(_STRIP_L))
        core = tok[lstrip:].rstrip(_STRIP_R)
        if len(core) < 8:
            continue
        before = text[max(0, m.start() - 30) : m.start()]
        if _SERIAL_CONTEXT.search(before):
            continue
        if looks_random(core, min_len):
            s = m.start() + lstrip
            out.append((s, s + len(core), "HOCH_ENTROPIE", "entropy"))
    return out
