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
    },
    "claude": {"model": "claude-opus-5-5", "effort": "medium", "fallbacks": "default", "max_tokens": 16000,
               "timeout_s": 120},
    "egress": {"trusted_hosts": [], "credential_env": [], "pseudonymize_personal_data": None},
    "guardrail": {"llm_check": "uncertain", "llm_check_model": "qwen3:8b", "entropy_min_len": 16,
                  "canary_interval_s": 3600},
    "pipeline": {"max_note_chars": 12000, "max_questions": 3},
    "dynamics": {
        "mode": "auto",
        "url": "http://127.0.0.1:8765/api/data/v9.2/msdyn_workorders",
        "timeout_s": 3,
        "max_retries": 3,
        "max_inline_wait_s": 5,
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
    "TECHDOC_LLM_CHECK": ("guardrail", "llm_check"),
    "TECHDOC_QUEUE_DB": ("paths", "queue_db"),
    "TECHDOC_OLLAMA_THINK": ("ollama", "think"),
    "TECHDOC_QUOTE_MODE": ("pipeline", "quote_mode"),
    "TECHDOC_CLAUDE_MODEL": ("claude", "model"),
    "TECHDOC_CLAUDE_EFFORT": ("claude", "effort"),
}
# config keys that would hold a credential: never in config.yaml, only in the environment
_SECRET_KEY_NAMES = ("api_key", "apikey", "key", "token", "secret", "password", "passwort", "auth_token")


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class ConfigError(ValueError):
    """config.yaml or an environment override is invalid. The message is safe to show."""


DYNAMICS_MODES = ("auto", "http", "file")
# (section, key, type): values that must be numbers / booleans
_NUMERIC = [("ollama", "timeout_s", float), ("ollama", "temperature", float), ("ollama", "num_ctx", int),
            ("azure", "timeout_s", float), ("claude", "timeout_s", float), ("claude", "max_tokens", int),
            ("guardrail", "entropy_min_len", int),
            ("pipeline", "max_note_chars", int), ("pipeline", "max_questions", int), ("dynamics", "timeout_s", float)]
# (section, key, default): on/off switches; "true"/"false"/"ja"/"nein"/1/0 from env overrides are accepted
_BOOLS = [("pipeline", "suggest_changes", True)]
_TRUE, _FALSE = {"true", "1", "yes", "ja", "on"}, {"false", "0", "no", "nein", "off", ""}
_MIN = {("pipeline", "max_note_chars"): 100, ("pipeline", "max_questions"): 0, ("guardrail", "entropy_min_len"): 8}


def _validate(cfg: dict[str, Any], source: str) -> dict[str, Any]:
    for sec in ("ollama", "azure", "guardrail", "pipeline", "dynamics", "paths"):
        if not isinstance(cfg.get(sec), dict):
            raise ConfigError(f"{source}: Abschnitt '{sec}' muss eine Zuordnung (key: value) sein")
    for sec, key, typ in _NUMERIC:
        v = cfg[sec].get(key)
        if isinstance(v, bool):
            raise ConfigError(f"{source}: {sec}.{key} muss eine Zahl sein")
        try:
            cfg[sec][key] = typ(v)
        except (TypeError, ValueError):
            raise ConfigError(f"{source}: {sec}.{key} muss eine Zahl sein, nicht {v!r}") from None
        low = _MIN.get((sec, key))
        if low is not None and cfg[sec][key] < low:
            raise ConfigError(f"{source}: {sec}.{key} muss mindestens {low} sein")
    for sec, key, default in _BOOLS:
        v = cfg[sec].get(key, default)
        if isinstance(v, bool):
            continue
        low = str(v).strip().lower()
        if low in _TRUE or low in _FALSE:
            cfg[sec][key] = low in _TRUE
        else:
            raise ConfigError(f"{source}: {sec}.{key} muss true oder false sein, nicht {v!r}")
    from .guardrail.llm_check import MODES as L4_MODES, mode_of
    l4m = mode_of(cfg["guardrail"].get("llm_check", "uncertain"))
    if l4m not in L4_MODES:
        raise ConfigError(f"{source}: guardrail.llm_check muss off, uncertain oder always sein, nicht {l4m!r}")
    cfg["guardrail"]["llm_check"] = l4m
    mode = str(cfg["dynamics"].get("mode", "")).strip().lower()
    if mode not in DYNAMICS_MODES:
        raise ConfigError(f"{source}: dynamics.mode muss einer von {', '.join(DYNAMICS_MODES)} sein, nicht {mode!r}")
    cfg["dynamics"]["mode"] = mode
    qm = str(cfg["pipeline"].get("quote_mode", "text")).strip().lower()
    if qm not in ("ids", "text"):
        raise ConfigError(f"{source}: pipeline.quote_mode muss ids oder text sein, nicht {qm!r}")
    cfg["pipeline"]["quote_mode"] = qm
    # retention: a typo must not delete everything (a negative period would purge the whole audit log)
    ret = cfg.get("retention") or {}
    if not isinstance(ret, dict):
        raise ConfigError(f"{source}: retention muss eine Zuordnung sein")
    for key, v in ret.items():
        try:
            days = float(v)
        except (TypeError, ValueError):
            raise ConfigError(f"{source}: retention.{key} muss eine Zahl (Tage) sein, nicht {v!r}") from None
        if isinstance(v, bool) or not days >= 1:
            raise ConfigError(f"{source}: retention.{key} muss mindestens 1 Tag sein, nicht {v!r}")
        ret[key] = days
    _no_credentials(cfg, source)
    # masking of names, e-mails and phone numbers for every model that leaves the machine; the old place
    # (azure.pseudonymize_personal_data) is still read so existing config files keep working
    eg = cfg["egress"]
    legacy = cfg["azure"].pop("pseudonymize_personal_data", None)
    v = eg.get("pseudonymize_personal_data")
    v = legacy if v is None else v
    if v is None:
        v = True
    if not isinstance(v, bool):
        low = str(v).strip().lower()
        if low not in _TRUE and low not in _FALSE:
            raise ConfigError(f"{source}: egress.pseudonymize_personal_data muss true oder false sein, nicht {v!r}")
        v = low in _TRUE
    eg["pseudonymize_personal_data"] = v
    eff = cfg["claude"].get("effort")
    eff = None if eff in (None, "", False) or str(eff).lower() in ("none", "off") else str(eff).strip().lower()
    if eff is not None and eff not in ("low", "medium", "high", "xhigh", "max"):
        raise ConfigError(f"{source}: claude.effort muss low, medium, high, xhigh, max oder off sein, nicht {eff!r}")
    cfg["claude"]["effort"] = eff
    hosts = (cfg.get("egress") or {}).get("trusted_hosts") or []
    if not isinstance(hosts, list) or not all(isinstance(h, str) for h in hosts):
        raise ConfigError(f"{source}: egress.trusted_hosts muss eine Liste von Hostnamen sein")
    names = cfg["egress"].get("credential_env") or []
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ConfigError(f"{source}: egress.credential_env muss eine Liste von Variablennamen sein")
    cfg["adapter"] = str(cfg.get("adapter", "")).strip()
    return cfg


def pseudonymize(cfg: dict[str, Any]) -> bool:
    """Mask personal data before a prompt leaves the machine? (default: yes)"""
    v = (cfg.get("egress") or {}).get("pseudonymize_personal_data")
    if v is None:                                   # a hand-built cfg dict, or the old key
        v = (cfg.get("azure") or {}).get("pseudonymize_personal_data", True)
    return v is not False


def _no_credentials(cfg: dict[str, Any], source: str) -> None:
    """A key or token written into config.yaml is refused: credentials belong in the environment
    (or `ant auth login`, a key vault). Names ending in _env hold a variable NAME and are fine."""
    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                name = str(k).lower()
                if name in _SECRET_KEY_NAMES and v not in (None, ""):
                    raise ConfigError(f"{source}: {path}{k} enthält offenbar Zugangsdaten – API-Schlüssel und Tokens "
                                      "gehören in Umgebungsvariablen (z. B. ANTHROPIC_API_KEY), nie in die Konfiguration")
                walk(v, f"{path}{k}.")
    walk(cfg, "")


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict[str, Any]:
    """Load config.yaml (if present), apply env overrides, then explicit overrides.

    Raises ConfigError with a readable German message for broken YAML or invalid values.
    """
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path) if path else Path(os.environ.get("TECHDOC_CONFIG", PROJECT_ROOT / "config.yaml"))
    if p.exists():
        try:
            loaded = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" (Zeile {mark.line + 1}, Spalte {mark.column + 1})" if mark else ""
            raise ConfigError(f"{p.name} ist kein gültiges YAML{where}") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(f"{p.name} nicht lesbar: {type(exc).__name__}") from None
        if not isinstance(loaded, dict):
            raise ConfigError(f"{p.name}: die Konfiguration muss eine Zuordnung (key: value) sein")
        cfg = _merge(cfg, loaded)
    for env, keys in ENV_OVERRIDES.items():
        if os.environ.get(env):
            node = cfg
            for k in keys[:-1]:
                node = node.setdefault(k, {})
            node[keys[-1]] = os.environ[env]
    if overrides:
        cfg = _merge(cfg, overrides)
    return _validate(cfg, p.name)


def resolve_path(cfg: dict, key: str) -> Path:
    p = Path(cfg["paths"][key])
    return p if p.is_absolute() else PROJECT_ROOT / p
