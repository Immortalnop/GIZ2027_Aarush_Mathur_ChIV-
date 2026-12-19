"""Layer 4 (optional): ask the local model whether a sentence describes a secret.

Only sentences that contain a credential-related cue word are sent, so the
check stays cheap. It runs against the *local* Ollama model only: sending
unredacted text to a cloud API would itself be a leak.
"""
from __future__ import annotations

import json
import re
import urllib.request
from typing import Callable

_CUE = re.compile(
    r"(?i)pass|kennw|\bpw\b|\bpin\b|zugang|login|anmelde|schl[üu]ssel|\bkey\b|code|token|secret|credential|wlan|admin"
)
_SENT = re.compile(r"[^.!?\n]+[.!?]?")

PROMPT = ("Enthält der folgende Satz ein Passwort, einen Schlüssel oder Zugangsdaten, "
          "auch umschrieben (z. B. 'Firmenname plus Jahreszahl')? Die bloße Erwähnung, dass ein "
          "Passwort geändert oder zurückgesetzt wurde, zählt NICHT. Antworte nur JA oder NEIN.\n\nSatz: ")


def make_llm_check(url: str = "http://localhost:11434", model: str = "qwen3:8b",
                   timeout_s: float = 60) -> Callable[[str], list[tuple[int, int]]]:
    def check(text: str) -> list[tuple[int, int]]:
        spans = []
        for m in _SENT.finditer(text):
            sent = m.group(0).strip()
            if len(sent) < 8 or not _CUE.search(sent) or "[GEHEIMNIS:" in sent and len(sent) < 60:
                continue
            body = {"model": model, "prompt": PROMPT + sent, "stream": False, "think": False,
                    "options": {"temperature": 0, "num_predict": 4}}
            req = urllib.request.Request(f"{url}/api/generate", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout_s) as r:
                answer = json.load(r).get("response", "").strip().upper()
            if answer.startswith("JA") or answer.startswith("YES"):
                spans.append(m.span())
        return spans
    return check
