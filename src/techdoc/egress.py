"""Egress gate: the one checkpoint every byte passes before it leaves the process.

Sinks: a model API (cloud, or an Ollama server that is not on this machine), the Dynamics
write-back (HTTP and the file outbox), the send queue and the audit log.

What it checks, on the raw text and on its normalised form:
 1. every layer-1/2 rule (formats, labelled credentials), layer 3 for cloud models
 2. salted fingerprints of every secret redacted from this ticket (a re-inserted secret)
 3. this installation's own credentials: every environment variable whose name marks a credential
    (…_API_KEY, …TOKEN, …SECRET, …PASSWORD, …), plus names registered from the configuration

It fails closed: if a check itself raises, the data does not leave. A block is written to the
audit log with the sink and the secret types only, never a value.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlparse

from .guardrail import RedactionContext, SecretLeakError, assert_clean, normalize

log = logging.getLogger("techdoc.egress")

# This installation's own credentials are found by variable NAME, not from a fixed list, so a
# renamed or newly added key is covered too. Values shorter than MIN_CREDENTIAL_LEN are ignored
# (flags like "1" or "true" are not keys).
CREDENTIAL_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_COMPAT_API_KEY", "AZURE_OPENAI_API_KEY",
                  "OPENAI_API_KEY", "TECHDOC_FINGERPRINT_KEY")
CREDENTIAL_NAME = re.compile(r"API_?KEY|ACCESS_?KEY|_KEY$|^KEY_|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|"
                             r"CREDENTIAL|CONNECTION_?STRING|_PAT$|_PWD$", re.IGNORECASE)
NOT_CREDENTIAL = frozenset({"PWD", "OLDPWD"})            # the shell's working directory, not a password
MIN_CREDENTIAL_LEN = 8
_registered: set[str] = set()


def register_credential_env(*names: str) -> None:
    """Add variable names whose values must never leave (e.g. a renamed Azure key, egress.credential_env)."""
    _registered.update(n for n in names if n)


def credential_env_names() -> list[str]:
    names = {n for n in os.environ if CREDENTIAL_NAME.search(n) and n not in NOT_CREDENTIAL}
    return sorted(names | set(CREDENTIAL_ENV) | _registered)


class EgressBlocked(SecretLeakError):
    """Data was stopped at the egress gate. The message names the sink and types, never values."""


def _own_credentials(extra_env: tuple[str, ...] = ()) -> list[str]:
    vals = []
    for name in credential_env_names() + list(extra_env):
        v = (os.environ.get(name) or "").strip()
        if len(v) >= MIN_CREDENTIAL_LEN:
            vals.append(v)
    return vals


def _text(data: Any) -> str:
    if isinstance(data, str):
        return data
    # ensure_ascii=False keeps umlauts and the like as written; both forms are checked below
    return json.dumps(data, ensure_ascii=False, default=str)


def _record(audit: Any, sink: str, reason: str) -> None:
    """Audit line for a block: sink and types only. Written directly (not through the gate)."""
    if not audit:
        return
    from datetime import datetime, timezone
    from pathlib import Path
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": "egress_blocked",
             "sink": sink, "grund": reason}
    try:
        p = Path(audit)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        log.warning("Egress-Sperre konnte nicht protokolliert werden (%s)", sink)


def check(sink: str, data: Any, ctx: RedactionContext | None = None, *, entropy: bool = False,
          extra_credential_env: tuple[str, ...] = (), audit: Any = None) -> None:
    """Raise EgressBlocked unless ``data`` is free of secrets.

    ``sink`` is a short name for messages and the audit log; ``audit`` the audit-log path for block
    records (None: not recorded, e.g. for the audit log itself).
    """
    try:
        text = _text(data)
        variants = {text}
        if not isinstance(data, str):
            variants.add(json.dumps(data, ensure_ascii=True, default=str))
        for cred in _own_credentials(extra_credential_env):
            for t in variants:
                if cred in t or cred in normalize(t):
                    raise SecretLeakError("Zugangsdaten dieser Installation (API-Schlüssel/Token) im Inhalt")
        for t in variants:
            assert_clean(t, ctx=ctx, entropy=entropy)
    except SecretLeakError as exc:
        reason = str(exc)
        _record(audit, sink, reason)
        log.warning("Egress gesperrt (%s): %s", sink, reason)
        raise EgressBlocked(f"Ausgang „{sink}“ gesperrt: {reason}") from None
    except Exception as exc:          # fail closed: a broken check never lets data through
        reason = f"Prüfung fehlgeschlagen ({type(exc).__name__})"
        _record(audit, sink, reason)
        raise EgressBlocked(f"Ausgang „{sink}“ gesperrt: {reason}") from None


# hosts that count as "this machine": loopback, the Docker host and the compose service name
DEFAULT_TRUSTED_HOSTS = ("localhost", "127.0.0.1", "::1", "host.docker.internal", "ollama")


def trusted_hosts(cfg: dict[str, Any] | None) -> tuple[str, ...]:
    extra = ((cfg or {}).get("egress") or {}).get("trusted_hosts") or ()
    return DEFAULT_TRUSTED_HOSTS + tuple(str(h).lower() for h in extra)


_MARKER = re.compile(r"\[s\d+\] ?")      # piece markers of quote_mode "ids" (segments.py)


def check_prompt(sink: str, prompt: str, ctx: RedactionContext | None = None, *, cloud: bool = True,
                 audit: Any = None) -> None:
    """Gate for a model prompt. Piece markers ("[s7] ") are ours and would split tokens so that the
    entropy layer misreads them: the content is checked without them (layer 3 for cloud models),
    the exact prompt as well with layers 1-2."""
    stripped = _MARKER.sub("", prompt)
    check(sink, stripped, ctx, entropy=cloud, audit=audit)
    if stripped != prompt:
        check(sink, prompt, ctx, audit=audit)


def is_trusted_url(url: str, cfg: dict[str, Any] | None = None) -> bool:
    """True if the URL points at this machine or a host the operator listed under egress.trusted_hosts.

    Anything else counts as leaving the machine: the model prompt then passes the gate, and the
    layer-4 check (which reads unredacted sentences) is not run there at all.
    """
    host = (urlparse(url).hostname or "").lower()
    return host.startswith("127.") or host in trusted_hosts(cfg)
