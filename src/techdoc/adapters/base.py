"""Adapter interface. Every model backend implements generate_json()."""
from __future__ import annotations

from typing import Any


class AdapterError(Exception):
    """Backend unreachable, timed out or returned something unusable."""


class AdapterUnavailable(AdapterError):
    """Backend not reachable at all (connection refused, missing credentials)."""


class BaseAdapter:
    name: str = "base"
    is_cloud: bool = False        # cloud adapters get pseudonymised input and a pre-send leak check
    is_rule_based: bool = False

    def __init__(self) -> None:
        self.last_prompt: str | None = None   # kept for the leakage tests (what was actually sent)

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    @property
    def leaves_machine(self) -> bool:
        """Does the prompt leave this machine? Then it passes the egress gate before it is sent."""
        return self.is_cloud

    def available(self) -> bool:
        return True

    def verify(self) -> tuple[bool, str]:
        """Live check (may send a small request, never note or ticket data). Default: available()."""
        ok = self.available()
        return ok, "verfügbar" if ok else "nicht verfügbar"

    def describe(self) -> str:
        return self.name
