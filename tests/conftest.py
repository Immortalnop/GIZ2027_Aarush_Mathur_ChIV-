"""Shared fixtures and fake adapters for the test suite."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# layer 4 calls a running local model; the fast suite must never depend on one (tests that
# exercise layer 4 use a fake model). `pytest -m llm` sets its own config.
os.environ.setdefault("TECHDOC_LLM_CHECK", "off")
# reuse detection on for the whole suite, so the zero-leak tests also read the registry file
# (a test-only key, invented, never used anywhere else)
os.environ.setdefault("TECHDOC_FINGERPRINT_KEY", "test-only-key-0123456789abcdefghijklmnop")

from techdoc.adapters import BaseAdapter, RuleBasedAdapter  # noqa: E402
from techdoc.config import load_config  # noqa: E402
from techdoc.evaluation import Case, load_cases  # noqa: E402

ALL_CASES: list[Case] = load_cases(include_variants=True)
SCENARIOS: list[Case] = [c for c in ALL_CASES if c.kind == "scenario"]
SECRET_CASES: list[Case] = [c for c in ALL_CASES if c.secrets]


@pytest.fixture
def cfg(tmp_path: Path) -> dict[str, Any]:
    """Config that writes only into tmp_path (file mode, no HTTP)."""
    return load_config(overrides={
        "adapter": "rule_based",
        "dynamics": {"mode": "file", "url": ""},
        "paths": {"outbox": str(tmp_path / "outbox"), "audit_log": str(tmp_path / "logs" / "audit.jsonl")},
    })


def read_all(tmp_path: Path) -> str:
    """Every file written under tmp_path (outbox, history, audit log, send queue).

    Read as raw bytes: the SQLite queue is binary, and a secret in any page of it (even a
    freed one) must still be found, so nothing is parsed, only decoded leniently.
    """
    return "\n".join(p.read_bytes().decode("utf-8", errors="replace") for p in tmp_path.rglob("*") if p.is_file())


def leaked(secret: str, blob: str) -> bool:
    if secret in blob:
        return True
    return any(secret[i : i + 8] in blob for i in range(len(secret) - 7))


class EchoAdapter(BaseAdapter):
    """Worst-case model: copies every input line (note AND ticket) into the report."""

    name = "echo"

    def generate_json(self, system: str, user: str, schema: dict) -> dict:
        self.last_prompt = system + "\n" + user
        lines = [ln.strip() for ln in user.splitlines() if ln.strip() and not ln.strip().startswith("<")]
        return {"arbeiten": [{"text": ln, "quelle": ln} for ln in lines], "aenderungen": [], "folgeaufgaben": []}


class LeakyAdapter(BaseAdapter):
    """A model that invents secret-looking content and a fake activity."""

    name = "leaky"

    def generate_json(self, system: str, user: str, schema: dict) -> dict:
        self.last_prompt = system + "\n" + user
        return {
            "arbeiten": [{"text": "Neues Passwort: Erfunden#Pw2026 gesetzt", "quelle": "Passwort: Erfunden#Pw2026"},
                         {"text": "Server komplett neu installiert", "quelle": "Server komplett neu installiert"}],
            "aenderungen": [{"text": "API-Key sk-proj-InventedKey1234567890abcdef eingetragen", "quelle": "x"}],
            "folgeaufgaben": [],
        }


class ScriptedAdapter(BaseAdapter):
    """Returns (or raises) the given responses in order."""

    name = "scripted"

    def __init__(self, responses: list[Any]) -> None:
        super().__init__()
        self.responses = list(responses)
        self.calls = 0

    def generate_json(self, system: str, user: str, schema: dict) -> dict:
        self.last_prompt = system + "\n" + user
        self.calls += 1
        r = self.responses.pop(0) if self.responses else {}
        if isinstance(r, Exception):
            raise r
        return r


class CloudEchoAdapter(EchoAdapter):
    """The echo model behind a cloud API: pseudonymised input, prompt passes the egress gate."""

    name = "cloud_echo"
    is_cloud = True


ADAPTER_FACTORIES = {"rule_based": RuleBasedAdapter, "echo": EchoAdapter, "leaky": LeakyAdapter,
                     "cloud_echo": CloudEchoAdapter}


def case_ids(cases: list[Case]) -> list[str]:
    return [c.id for c in cases]


def dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)
