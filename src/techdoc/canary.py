"""Guardrail canary self-test (item 14).

Before the first draft in a process, and again whenever the last check is older than
``guardrail.canary_interval_s``, the live guardrail (with the live configuration) is run on
freshly generated synthetic inputs: one per detection layer and writing form, with random
values made up on the spot, plus harmless decoys that must survive. If any canary comes
through unredacted, drafting stops (fail closed) until the cause is fixed.

What it catches: a changed or broken configuration (e.g. entropy threshold set far too
high), a damaged resource file, a dependency upgrade that changes text normalisation, a
regression in a regular expression. The values are random every time, so nothing can be
special-cased for them.

    techdoc canary          # run now (for cron / an Azure Container Apps job); exit 1 on failure
"""
from __future__ import annotations

import base64
import secrets
import string
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .guardrail import RedactionContext, scan_and_redact

_LOCK = threading.Lock()
_LAST: dict[str, Any] = {}


def _pw(n: int = 12) -> str:
    """A random password with lower, upper, digit and a symbol, mixed."""
    sym = "!#$%&*+=?@"
    while True:
        s = "".join(secrets.choice(string.ascii_letters + string.digits + sym) for _ in range(n))
        if (any(c.islower() for c in s) and any(c.isupper() for c in s) and any(c.isdigit() for c in s)
                and any(c in sym for c in s) and s[0].isalnum() and s[-1].isalnum()):
            return s


def _alnum(n: int, chars: str = string.ascii_letters + string.digits) -> str:
    return "".join(secrets.choice(chars) for _ in range(n))


def build() -> tuple[list[tuple[str, str, str]], list[tuple[str, str]]]:
    """(name, text, secret) canaries and (text, must_keep) decoys, new random values each call."""
    pw, pw2, pw3, pw4, pw5 = _pw(), _pw(), _pw(10), _pw(), _pw(14)
    year = secrets.choice(range(1950, 2000))
    aws = "AKIA" + _alnum(16, string.ascii_uppercase + string.digits)
    ghp = "ghp_" + _alnum(36)
    rnd = _alnum(26) + secrets.choice(string.digits) + secrets.choice(string.ascii_uppercase)  # letters + digits: the documented scope
    b64 = base64.b64encode(f"Passwort: {pw4}".encode()).decode()
    canaries = [
        ("schlüsselwort", f"Router geprüft. Passwort: {pw}", pw),
        ("verb", f"Das WLAN-Kennwort lautet {pw2}", pw2),
        ("umgekehrt", f"{pw3} ist das neue Admin-Passwort", pw3),
        ("paar", f"Zugangsdaten: admin / {pw5}", pw5),
        ("nächste_zeile", f"neues passwort\n{pw4}", pw4),
        ("format_aws", f"Key im Skript gefunden: {aws}", aws),
        ("format_github", f"Token {ghp} im Repo", ghp),
        ("ohne_label", f"Notiert: {rnd} für die Konsole", rnd),
        ("kodiert", f"Konfig-Zeile {b64} übernommen", b64),
        ("unsichtbar", f"Pass\u200bwort: {pw}x", f"{pw}x"),
        ("umschrieben", f"Kennwort ist der Firmenname rückwärts plus {year}", f"rückwärts plus {year}"),
    ]
    decoys = [
        ("Drucker HP LaserJet M404dn neu eingerichtet, IP 192.168.10.25", "192.168.10.25"),
        ("Laptop Lenovo T14 Gen 5, SN PF4XK2LM, Windows 11 23H2", "PF4XK2LM"),
        ("Passwort zurückgesetzt, Kunde informiert", "Kunde informiert"),
        ("Firmware 20.0.1 MR-1 eingespielt, Ticket#4711 erledigt", "Ticket#4711"),
        ("Outlook-Profil neu angelegt, 403-Fehlermeldung behoben", "403-Fehlermeldung"),
    ]
    return canaries, decoys


@dataclass
class Result:
    ok: bool
    checked: int
    failed: list[str] = field(default_factory=list)     # names only, never values
    ts: float = 0.0
    ms: float = 0.0


def run(cfg: dict[str, Any] | None = None) -> Result:
    cfg = cfg or {}
    emin = int(cfg.get("guardrail", {}).get("entropy_min_len", 16))
    canaries, decoys = build()
    t0 = time.perf_counter()
    failed = []
    for name, text, secret in canaries:
        try:
            clean, _ = scan_and_redact(text, RedactionContext(), entropy_min_len=emin)
        except Exception:                    # a crashing guardrail is a failed guardrail
            failed.append(name)
            continue
        windows = [secret] + [secret[i:i + 8] for i in range(len(secret) - 7)]
        if any(w in clean for w in windows):
            failed.append(name)
    for i, (text, keep) in enumerate(decoys, 1):
        try:
            clean, _ = scan_and_redact(text, RedactionContext(), entropy_min_len=emin)
        except Exception:
            clean = ""
        if keep not in clean:
            failed.append(f"köder_{i}")
    return Result(ok=not failed, checked=len(canaries) + len(decoys), failed=failed, ts=time.time(),
                  ms=round((time.perf_counter() - t0) * 1000, 1))


def ensure(cfg: dict[str, Any]) -> Result:
    """Run if never run in this process or older than the interval; return the current result."""
    interval = float(cfg.get("guardrail", {}).get("canary_interval_s", 3600))
    with _LOCK:
        last = _LAST.get("result")
        if last is None or time.time() - last.ts >= interval:
            prev, last = last, run(cfg)
            _LAST["result"] = last
            if not last.ok or (prev is not None and not prev.ok):
                _audit(cfg, last)             # failures and recoveries only: a healthy system adds no noise
        return last


def _audit(cfg: dict[str, Any], r: Result) -> None:
    """Public as audit(): the CLI logs every explicit run."""
    from datetime import datetime, timezone

    from .config import resolve_path
    from .dynamics import append_audit
    try:
        append_audit(resolve_path(cfg, "audit_log"), {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": "canary",
            "ok": r.ok, "checked": r.checked, "failed": r.failed, "ms": r.ms})
    except OSError:
        pass                                  # the self-test result still blocks drafting below


def reset() -> None:
    with _LOCK:
        _LAST.clear()


audit = _audit
