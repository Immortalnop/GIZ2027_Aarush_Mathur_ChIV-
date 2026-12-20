"""Layer 4: ask the local model whether a sentence describes a secret.

Modes (guardrail.llm_check):
- ``uncertain`` (default): only sentences that contain a credential cue word ("Passwort",
  "Zugang", "Login" …) and where layers 1–3 found nothing. That is exactly where a secret
  described in words ("das übliche mit dem Hundenamen") could slip through, so the model
  is asked only when the rules are unsure: usually 0–2 short calls per note.
- ``always``: every sentence with a cue word (slower).
- ``off``.

It runs against the *local* Ollama model only: sending unredacted text to a cloud API
would itself be a leak. If Ollama is not reachable, nothing is sent and the draft says
so; layers 1–3 still apply.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from typing import Callable

MODES = ("off", "uncertain", "always")

_CUE = re.compile(
    r"(?i)pass|kennw|\bpw\b|\bpin\b|zugang|login|anmelde|schl[üu]ssel|\bkey\b|code|token|secret|credential|wlan|admin"
)
# A sentence ends at . ! ? only when whitespace or the end follows: "admin.brandt / X", "Update 18.2"
# and "\\nas01" stay in one piece (a dot inside a user name used to split the password off).
_SENT = re.compile(r"(?:[^.!?\n]|[.!?]+(?=[^\s.!?]))+[.!?]*")

PROMPT = ("Enthält der folgende Satz ein Passwort, einen Schlüssel oder Zugangsdaten, "
          "auch umschrieben (z. B. 'Firmenname plus Jahreszahl')? Die bloße Erwähnung, dass ein "
          "Passwort geändert oder zurückgesetzt wurde, zählt NICHT. Antworte nur JA oder NEIN.\n\nSatz: ")


def mode_of(value: object) -> str:
    """Config value -> mode. Booleans keep their old meaning (true = always, false = off)."""
    if isinstance(value, bool):
        return "always" if value else "off"
    v = str(value).strip().lower()
    return {"true": "always", "false": "off", "": "off", "ja": "always", "nein": "off"}.get(v, v)


def candidate_sentences(text: str, covered: list[tuple[int, int]] | tuple = ()) -> list[tuple[int, int, str]]:
    """Sentences worth asking about: a cue word, not trivially short, not already covered by layers 1-3."""
    out = []
    for m in _SENT.finditer(text):
        sent = m.group(0).strip()
        if len(sent) < 8 or not _CUE.search(sent) or "[GEHEIMNIS:" in sent and len(sent) < 60:
            continue
        s, e = m.span()
        if any(cs < e and s < ce for cs, ce in covered):
            continue
        out.append((s, e, sent))
    return out


_REACHABLE: dict[str, tuple[float, bool]] = {}


def reachable(url: str, ttl_s: float = 60) -> bool:
    """Is the local Ollama answering? Cached for ttl_s so a missing server costs one quick probe."""
    hit = _REACHABLE.get(url)
    if hit and time.monotonic() - hit[0] < ttl_s:
        return hit[1]
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=1.5) as r:
            ok = r.status == 200
    except (OSError, ValueError):
        ok = False
    _REACHABLE[url] = (time.monotonic(), ok)
    return ok


def make_llm_check(url: str = "http://localhost:11434", model: str = "qwen3:8b",
                   timeout_s: float = 60, only_uncertain: bool = False) -> Callable[..., list[tuple[int, int]]]:
    def check(text: str, covered: list[tuple[int, int]] | tuple = ()) -> list[tuple[int, int]]:
        spans = []
        for s, e, sent in candidate_sentences(text, covered if only_uncertain else ()):
            body = {"model": model, "prompt": PROMPT + sent, "stream": False, "think": False,
                    "options": {"temperature": 0, "num_predict": 4}}
            req = urllib.request.Request(f"{url}/api/generate", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout_s) as r:
                answer = json.load(r).get("response", "").strip().upper()
            check.calls += 1
            if answer.startswith("JA") or answer.startswith("YES"):
                spans.append((s, e))
        return spans
    check.accepts_covered = True       # detect() passes the spans layers 1-3 already found
    check.only_uncertain = only_uncertain
    check.calls = 0
    return check
