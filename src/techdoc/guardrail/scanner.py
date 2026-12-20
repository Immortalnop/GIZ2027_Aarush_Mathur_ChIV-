"""The secret guardrail: scan_and_redact, scan_obj, assert_clean.

Run at three points of the pipeline:
  pass 1  on the note and every ticket field, before any model sees them
  pass 2  on the model output
  pass 3  on the technician's edited text, right before write-back

Fail-closed: if a scan raises for any reason, the whole text is replaced by a
placeholder instead of being passed on unscanned.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..models import Finding
from .entropy import find_entropy_spans, looks_random
from .keywords import find_keyword_spans
from .normalize import normalize
from .patterns import find_format_spans

log = logging.getLogger("techdoc.guardrail")

PLACEHOLDER_RE = re.compile(r"\[GEHEIMNIS:([A-Z_]+?)_(\d+)\]")
_B64_TOKEN = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_TOKEN = re.compile(r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{2}){8,}(?![0-9a-fA-F])")

# JSON keys whose value is a secret no matter what it looks like
_SECRET_KEY = re.compile(
    r"(?:^|[_\-.\s])(pass(?:word|wort|wd)?|pwd|pw|kennwort|secret|client_?secret|token|api_?key|apikey|"
    r"credentials?|private_?key|pin|puk|psk|wlan_?(?:key|schluessel|schlüssel|passwort)|"
    r"recovery_?key|wiederherstellungsschluessel|connection_?string|conn_?str|access_?key|sas)(?:$|[_\-.\s])",
    re.IGNORECASE,
)
_KEY_TYPES = [
    (re.compile(r"wlan|psk|wpa", re.I), "WLAN_KEY"),
    (re.compile(r"recovery|wiederherstell", re.I), "RECOVERY_KEY"),
    (re.compile(r"connection|conn_?str|sas", re.I), "CONNECTION_STRING"),
    (re.compile(r"pin|puk", re.I), "PIN"),
    (re.compile(r"token", re.I), "TOKEN"),
    (re.compile(r"secret|api|access|private", re.I), "API_KEY"),
    (re.compile(r"credential", re.I), "ZUGANGSDATEN"),
]
_LAYER_OF_RULE = {"format": 1, "keyword": 2, "described": 2, "reversed": 2, "encoded": 1, "entropy": 3, "llm": 4}


class SecretLeakError(Exception):
    """Raised by assert_clean. The message names types, never values."""


@dataclass
class RedactionContext:
    """Shared across one ticket so the same secret always gets the same placeholder."""

    salt: bytes = field(default_factory=lambda: os.urandom(16))
    counters: dict[str, int] = field(default_factory=dict)
    by_value: dict[str, str] = field(default_factory=dict)  # sha256(value) -> placeholder
    fingerprints: set[tuple[int, str]] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    # keyed HMAC per placeholder, for reuse detection across customers (secret_registry.py);
    # only set when a key is configured. The value itself is never kept.
    fp_key: bytes | None = None
    keyed: dict[str, tuple[str, str]] = field(default_factory=dict)   # placeholder -> (typ, hmac)
    shapes: dict[str, str] = field(default_factory=dict)              # placeholder -> class mask (no characters)
    # per-customer "not a secret" exceptions approved by a team lead (keyed HMACs), layer 3 only
    allow_fps: frozenset[str] = frozenset()
    allowlisted: int = 0

    def _h(self, s: str) -> str:
        return hashlib.sha256(self.salt + s.encode("utf-8")).hexdigest()

    def placeholder(self, typ: str, value: str) -> str:
        key = self._h(value.strip())
        if key in self.by_value:
            return self.by_value[key]
        n = self.counters.get(typ, 0) + 1
        self.counters[typ] = n
        ph = f"[GEHEIMNIS:{typ}_{n}]"
        self.by_value[key] = ph
        self.remember(value)
        if self.fp_key is not None:
            from ..secret_registry import SKIP_TYPES, keyed_fp
            if typ not in SKIP_TYPES:
                self.keyed[ph] = (typ, keyed_fp(self.fp_key, value))
        if typ == "HOCH_ENTROPIE":
            from ..explain import shape
            self.shapes[ph] = shape(value.strip())
        return ph

    def remember(self, value: str) -> None:
        """Store salted fingerprints of a secret so a later re-paste can be detected."""
        for v in {value, value.strip(), value.strip(".,;:!?()\"' "), value.replace("\n", "")}:
            if len(v) >= 6:
                self.fingerprints.add((len(v), self._h(v)))

    def contains_known_secret(self, text: str) -> bool:
        if not self.fingerprints or not text:
            return False
        variants = {text, normalize(text)}
        lengths = {n for n, _ in self.fingerprints}
        for t in variants:
            for n in lengths:
                for i in range(0, max(0, len(t) - n + 1)):
                    if (n, self._h(t[i : i + n])) in self.fingerprints:
                        return True
        return False


# ---------------------------------------------------------------- detection
def _encoded_spans(text: str) -> list[tuple[int, int, str, str]]:
    """base64 / hex blobs whose decoded content contains a secret."""
    out = []
    for rx, decode in ((_B64_TOKEN, _b64), (_HEX_TOKEN, _hex)):
        for m in rx.finditer(text):
            decoded = decode(m.group(0))
            if decoded and (find_format_spans(decoded) or find_keyword_spans(decoded)):
                out.append((m.start(), m.end(), "KODIERT", "encoded"))
    return out


def _b64(s: str) -> str | None:
    try:
        raw = base64.b64decode(s + "=" * (-len(s) % 4), validate=True)
        txt = raw.decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    printable = sum(ch.isprintable() or ch in "\n\t" for ch in txt)
    return txt if txt and printable / len(txt) > 0.95 else None


def _hex(s: str) -> str | None:
    try:
        txt = bytes.fromhex(s).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    printable = sum(ch.isprintable() for ch in txt)
    return txt if txt and printable / len(txt) > 0.95 else None


def detect(text: str, *, entropy: bool = True, entropy_min_len: int = 16,
           llm_check: Callable[[str], list[tuple[int, int]]] | None = None,
           ctx: RedactionContext | None = None) -> list[tuple[int, int, str, int]]:
    """Return merged spans (start, end, typ, layer) on already-normalised text."""
    raw: list[tuple[int, int, str, str]] = []
    raw += [(s, e, t, "format") for s, e, t, _ in find_format_spans(text)]
    raw += [(s, e, t, r) for s, e, t, r in find_keyword_spans(text)]
    raw += _encoded_spans(text)
    if entropy:
        raw += find_entropy_spans(text, entropy_min_len)
    if llm_check is not None:
        try:
            if getattr(llm_check, "accepts_covered", False):
                found = llm_check(text, covered=[(s, e) for s, e, _, _ in raw])
            else:
                found = llm_check(text)
            raw += [(s, e, "UMSCHRIEBEN", "llm") for s, e in found]
        except Exception as exc:  # layer 4 is optional; layers 1-3 still apply
            if ctx is not None:
                ctx.warnings.append(f"LLM-Prüfung (Schicht 4) nicht verfügbar: {type(exc).__name__}")

    raw = _refine_entropy(text, raw)
    protected = [m.span() for m in PLACEHOLDER_RE.finditer(text)]
    spans = []
    for s, e, t, rule in raw:
        if e <= s:
            continue
        # never re-redact an existing placeholder, but trim spans that touch one
        inside = [p for p in protected if p[0] <= s and e <= p[1]]
        if inside:
            continue
        for ps, pe in protected:
            if ps < e and s < pe:
                if s < ps:
                    e = ps
                else:
                    s = pe
        if e <= s or not text[s:e].strip():
            continue
        spans.append((s, e, t, _LAYER_OF_RULE.get(rule, 2)))

    spans.sort(key=lambda x: (x[0], -x[1]))
    merged: list[list] = []
    for s, e, t, layer in spans:
        if merged and s <= merged[-1][1]:
            last = merged[-1]
            last[1] = max(last[1], e)
            if layer < last[3]:
                last[2], last[3] = t, layer
        else:
            merged.append([s, e, t, layer])
    return [tuple(m) for m in merged]  # type: ignore[misc]


def _refine_entropy(text: str, raw: list[tuple[int, int, str, str]]) -> list[tuple[int, int, str, str]]:
    """Drop an entropy span that only exists because of a secret a precise rule already covers.

    Keeps readable structure (e.g. AccountName=... in a connection string) as long as
    what remains of the token, with the precise spans removed, no longer looks random.
    """
    precise = [(s, e) for s, e, _, r in raw if r != "entropy"]
    out = []
    for s, e, t, rule in raw:
        if rule != "entropy" or not any(ps < e and s < pe for ps, pe in precise):
            out.append((s, e, t, rule))
            continue
        chars = list(text[s:e])
        for ps, pe in precise:
            for i in range(max(s, ps), min(e, pe)):
                chars[i - s] = " "
        rest = "".join(chars)
        pieces = [p for p in re.split(r"[\s;&=,|\"']+", rest) if p]
        if any(looks_random(p.strip(":/@?"), 12) for p in pieces):
            out.append((s, e, t, rule))
    return out


# ---------------------------------------------------------------- redaction
def scan_and_redact(text: str, ctx: RedactionContext | None = None, *, feld: str = "notiz",
                    entropy: bool = True, entropy_min_len: int = 16,
                    llm_check: Callable[[str], list[tuple[int, int]]] | None = None) -> tuple[str, list[Finding]]:
    """Normalise, detect and replace every secret. Returns (clean_text, findings)."""
    ctx = ctx or RedactionContext()
    if text is None:
        return "", []
    try:
        t = normalize(text)
        spans = detect(t, entropy=entropy, entropy_min_len=entropy_min_len, llm_check=llm_check, ctx=ctx)
        if ctx.allow_fps and ctx.fp_key is not None:
            from ..secret_registry import keyed_fp
            kept = [sp for sp in spans if not (sp[3] == 3 and keyed_fp(ctx.fp_key, t[sp[0]:sp[1]]) in ctx.allow_fps)]
            ctx.allowlisted += len(spans) - len(kept)
            spans = kept
        findings: list[Finding] = []
        for s, e, typ, layer in sorted(spans, key=lambda x: x[0]):   # number placeholders in reading order
            findings.append(Finding(typ=typ, layer=layer, feld=feld, start=s, end=e,
                                    platzhalter=ctx.placeholder(typ, t[s:e])))
        out = t
        for f in reversed(findings):
            out = out[: f.start] + f.platzhalter + out[f.end :]
        return out, findings
    except Exception as exc:  # fail closed
        log.error("Scanner-Fehler (%s): Text vollständig entfernt", type(exc).__name__)
        ph = ctx.placeholder("SCAN_FEHLER", f"__scan_error__{id(text)}")
        return ph, [Finding(typ="SCAN_FEHLER", layer=0, feld=feld, platzhalter=ph)]


def _key_type(key: str) -> str:
    for rx, typ in _KEY_TYPES:
        if rx.search(key):
            return typ
    return "PASSWORT"


def is_secret_key(key: str) -> bool:
    k = re.sub(r"([a-z])([A-Z])", r"\1_\2", str(key)).lower()
    return bool(_SECRET_KEY.search(f"_{k}_"))


def scan_obj(obj: Any, ctx: RedactionContext | None = None, *, path: str = "ticket",
             **kw: Any) -> tuple[Any, list[Finding]]:
    """Recursively redact every string in a JSON-like object.

    Values under a secret-looking key ("pass", "api_key", "pin", ...) are replaced
    entirely, whatever they look like (structural layer 0).
    """
    ctx = ctx or RedactionContext()
    findings: list[Finding] = []

    def clean_key(k: Any, p: str) -> Any:
        # a field *name* can hold a secret too: {"WLAN Passwort Gast!Key#77": "siehe oben"}
        if not isinstance(k, str) or not k.strip():
            return k
        ck, f = scan_and_redact(k, ctx, feld=f"{p}.<feldname>", **kw)
        findings.extend(f)
        return ck

    def walk(o: Any, p: str, secret_key: bool) -> Any:
        if isinstance(o, dict):
            out: dict[Any, Any] = {}
            for k, v in o.items():
                ck = clean_key(k, p)
                while ck in out:                      # two names redacted to the same placeholder
                    ck = f"{ck}_"
                out[ck] = walk(v, f"{p}.{ck}", is_secret_key(str(k)))
            return out
        if isinstance(o, (list, tuple)):
            return [walk(v, f"{p}[{i}]", secret_key) for i, v in enumerate(o)]
        if secret_key and o not in (None, "", True, False) and not (isinstance(o, str) and PLACEHOLDER_RE.fullmatch(o.strip())):
            typ = _key_type(p.rsplit(".", 1)[-1])
            ph = ctx.placeholder(typ, str(o))
            findings.append(Finding(typ=typ, layer=0, feld=p, platzhalter=ph))
            return ph
        if isinstance(o, str):
            clean, f = scan_and_redact(o, ctx, feld=p, **kw)
            findings.extend(f)
            return clean
        return o

    return walk(obj, path, False), findings


# ---------------------------------------------------------------- final gate
def assert_clean(text: str, canaries: list[str] | tuple[str, ...] = (), ctx: RedactionContext | None = None,
                 *, entropy: bool = False) -> None:
    """Raise SecretLeakError if anything secret-like is still present.

    Checks: planted canaries (tests), every layer-1/2 rule, optionally layer 3,
    and salted fingerprints of secrets redacted earlier in the same ticket.
    """
    if not text:
        return
    n = normalize(text)
    for c in canaries:
        if c and (c in text or c in n or normalize(c) in n):
            raise SecretLeakError("Bekanntes Testgeheimnis im Text gefunden")
    spans = detect(n, entropy=entropy)
    if spans:
        types = sorted({s[2] for s in spans})
        raise SecretLeakError("Geheimnis-Muster im Text: " + ", ".join(types))
    if ctx is not None and ctx.contains_known_secret(text):
        raise SecretLeakError("Ein zuvor entferntes Geheimnis wurde wieder eingefügt")
