"""Pluggable model adapters. Choose one in config.yaml (adapter: rule_based | ollama | claude | azure | openai_compat)."""
from __future__ import annotations

import os
from typing import Any

from ..egress import is_trusted_url, register_credential_env
from .base import AdapterError, AdapterUnavailable, BaseAdapter
from .claude import ClaudeAdapter
from .ollama import OllamaAdapter
from .openai_compat import AzureOpenAIAdapter, OpenAICompatibleAdapter
from .rule_based import RuleBasedAdapter

ADAPTER_NAMES = ("rule_based", "ollama", "claude", "azure", "openai_compat")


def get_adapter(cfg: dict[str, Any], name: str | None = None) -> BaseAdapter:
    name = (name or cfg.get("adapter") or "rule_based").lower().replace("-", "_")
    # names of variables that hold credentials, also when renamed in config.yaml (egress gate)
    register_credential_env(str((cfg.get("azure") or {}).get("key_env") or ""),
                            *[str(n) for n in ((cfg.get("egress") or {}).get("credential_env") or [])])
    if name in ("rule_based", "regelbasiert", "rules"):
        return RuleBasedAdapter()
    if name == "ollama":
        o = cfg.get("ollama", {})
        return OllamaAdapter(url=o.get("url", "http://localhost:11434"), model=o.get("model", "qwen3:8b"),
                             timeout_s=o.get("timeout_s", 180), temperature=o.get("temperature", 0),
                             num_ctx=o.get("num_ctx", 8192), think=_think(o.get("think", False)),
                             trusted=is_trusted_url(o.get("url", "http://localhost:11434"), cfg))
    if name in ("claude", "anthropic"):
        return ClaudeAdapter.from_config(cfg.get("claude", {}))
    if name == "azure":
        return AzureOpenAIAdapter.from_env(cfg.get("azure", {}))
    if name == "openai_compat":
        oc = cfg.get("openai_compat") or {}
        return OpenAICompatibleAdapter(base_url=os.environ.get("OPENAI_COMPAT_BASE_URL", ""),
                                       api_key=os.environ.get("OPENAI_COMPAT_API_KEY", ""),
                                       model=oc.get("model") or os.environ.get("OPENAI_COMPAT_MODEL", ""))
    raise ValueError(f"Unbekannter Adapter: {name!r} (erlaubt: {', '.join(ADAPTER_NAMES)})")


__all__ = ["AdapterError", "AdapterUnavailable", "BaseAdapter", "OllamaAdapter", "ClaudeAdapter", "AzureOpenAIAdapter",
           "OpenAICompatibleAdapter", "RuleBasedAdapter", "get_adapter", "ADAPTER_NAMES"]


def _think(v: Any) -> Any:
    """false/true, or a level for models that take one (gpt-oss: low | medium | high)."""
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("", "false", "0", "off", "no", "nein"):
            return False
        if t in ("true", "1", "on", "yes", "ja"):
            return True
        return t
    return v
