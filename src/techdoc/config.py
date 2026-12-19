"""Configuration loading. config.yaml + environment overrides + safe defaults."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

def _find_root() -> Path:
    """Project folder holding config.yaml and data/.

    1. TECHDOC_HOME, 2. the source checkout (editable install), 3. the current directory
    (an installed package, e.g. in the Docker image with WORKDIR /app).
    """
    env = os.environ.get("TECHDOC_HOME")
    if env:
        return Path(env).resolve()
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "config.yaml").exists() or (checkout / "data").is_dir():
        return checkout
    return Path.cwd().resolve()


PROJECT_ROOT = _find_root()

DEFAULTS: dict[str, Any] = {
    "adapter": "rule_based",
    "ollama": {
        "url": "http://localhost:11434",
        "model": "qwen3:8b",
        "timeout_s": 180,
        "temperature": 0,
        "num_ctx": 8192,
        "think": False,
    },
    "azure": {
        "endpoint_env": "AZURE_OPENAI_ENDPOINT",
        "key_env": "AZURE_OPENAI_API_KEY",
        "deployment_env": "AZURE_OPENAI_DEPLOYMENT",
        "api_version": "2024-10-21",
        "timeout_s": 60,
        "pseudonymize_personal_data": True,
    },
    "guardrail": {"llm_check": False, "llm_check_model": "qwen3:8b", "entropy_min_len": 16},
    "pipeline": {"max_note_chars": 12000, "max_questions": 3},
    "dynamics": {
        "mode": "auto",
        "url": "http://127.0.0.1:8765/api/data/v9.2/msdyn_workorders",
        "timeout_s": 3,
    },
    "paths": {
        "scenarios": "data/scenarios",
        "outbox": "outbox",
        "audit_log": "logs/audit.jsonl",
        "app_log": "logs/techdoc.log",
    },
}

ENV_OVERRIDES = {
    "TECHDOC_ADAPTER": ("adapter",),
    "TECHDOC_OLLAMA_URL": ("ollama", "url"),
    "TECHDOC_OLLAMA_MODEL": ("ollama", "model"),
    "TECHDOC_DYNAMICS_MODE": ("dynamics", "mode"),
    "TECHDOC_DYNAMICS_URL": ("dynamics", "url"),
    "TECHDOC_OUTBOX": ("paths", "outbox"),
    "TECHDOC_AUDIT_LOG": ("paths", "audit_log"),
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict[str, Any]:
    """Load config.yaml (if present), apply env overrides, then explicit overrides."""
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path) if path else Path(os.environ.get("TECHDOC_CONFIG", PROJECT_ROOT / "config.yaml"))
    if p.exists():
        with p.open(encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{p}: config must be a mapping")
        cfg = _merge(cfg, loaded)
    for env, keys in ENV_OVERRIDES.items():
        if os.environ.get(env):
            node = cfg
            for k in keys[:-1]:
                node = node.setdefault(k, {})
            node[keys[-1]] = os.environ[env]
    if overrides:
        cfg = _merge(cfg, overrides)
    return cfg


def resolve_path(cfg: dict, key: str) -> Path:
    p = Path(cfg["paths"][key])
    return p if p.is_absolute() else PROJECT_ROOT / p
