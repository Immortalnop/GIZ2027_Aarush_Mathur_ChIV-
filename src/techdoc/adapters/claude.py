"""Claude through the Anthropic API (optional extra: pip install -e ".[claude]").

Credentials are never read from config.yaml. The SDK finds them itself, in this order:
ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, then a profile saved by `ant auth login`
(browser sign-in to a Claude Console account; usage is billed to that Console organisation).

Like every cloud backend the prompt is already redacted and pseudonymised, and it passes
the egress gate (layers 1-3, this ticket's redacted secrets, own credentials) before it is sent.
"""
from __future__ import annotations

import os
from typing import Any

from .. import egress
from ..guardrail import SecretLeakError
from .base import AdapterError, AdapterUnavailable, BaseAdapter
from .ollama import parse_json_content

DEFAULT_MODEL = "claude-opus-5-5"
# models that accept server-side refusal fallbacks (fallbacks: "default")
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeAdapter(BaseAdapter):
    name = "claude"
    is_cloud = True

    def __init__(self, model: str = DEFAULT_MODEL, effort: str | None = "medium", fallbacks: str = "default",
                 max_tokens: int = 16000, timeout_s: float = 120, client: Any = None) -> None:
        super().__init__()
        self.model, self.effort, self.fallbacks = model, (effort or None), fallbacks
        self.max_tokens, self.timeout = int(max_tokens), float(timeout_s)
        self._client = client            # tests inject a fake; otherwise built on first use

    @classmethod
    def from_config(cls, c: dict[str, Any]) -> "ClaudeAdapter":
        return cls(model=str(c.get("model") or DEFAULT_MODEL), effort=c.get("effort", "medium"),
                   fallbacks=str(c.get("fallbacks", "default")), max_tokens=c.get("max_tokens", 16000),
                   timeout_s=c.get("timeout_s", 120))

    def describe(self) -> str:
        return f"claude:{self.model}"

    def available(self) -> bool:
        """Offline: are credentials configured? Resolved exactly as the SDK does (key, token, profile,
        workload identity), without a request. Whether they still work only verify() can tell."""
        if self._client is not None:
            return True
        try:
            import anthropic  # noqa: F401
            from anthropic.lib.credentials import default_credentials
        except ImportError:
            return False
        if os.environ.get("ANTHROPIC_API_KEY"):
            return True
        try:
            return default_credentials() is not None
        except Exception:                 # a broken or unreadable profile: not usable
            return False

    def verify(self) -> tuple[bool, str]:
        """Live check with a free request (Models API): sign-in valid and model known?

        Returns (ok, German reason). Sends no note, ticket or prompt.
        """
        if not self.available():
            return False, "keine Zugangsdaten: `ant auth login` oder ANTHROPIC_API_KEY setzen"
        try:
            import anthropic
            errors: tuple[Any, ...] = (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                                       anthropic.NotFoundError, anthropic.APIStatusError,
                                       anthropic.APIConnectionError, anthropic.CredentialsError)
        except ImportError:
            anthropic, errors = None, ()
        try:
            self._get_client().models.retrieve(self.model)
        except errors as exc:
            if isinstance(exc, (anthropic.AuthenticationError, anthropic.CredentialsError)):
                return False, "Anmeldung abgelaufen oder ungültig: `ant auth login` erneut ausführen bzw. Schlüssel prüfen"
            if isinstance(exc, anthropic.PermissionDeniedError):
                return False, "Zugang ohne Berechtigung für die API"
            if isinstance(exc, anthropic.NotFoundError):
                return False, f"Modell „{self.model}“ nicht gefunden"
            if isinstance(exc, anthropic.APIStatusError):
                return False, f"Claude-API antwortet mit HTTP {exc.status_code}"
            return False, "Claude-API nicht erreichbar"
        return True, "Anmeldung gültig, Modell vorhanden"

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise AdapterUnavailable('Paket „anthropic“ fehlt: pip install -e ".[claude]"') from exc
            self._client = anthropic.Anthropic(timeout=self.timeout, max_retries=2)
        return self._client

    def _request(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        req: dict[str, Any] = {
            "model": self.model, "max_tokens": self.max_tokens,
            "system": system + "\nAntworte ausschließlich mit einem JSON-Objekt nach diesem Schema, ohne "
                               "Text davor oder danach: " + str(schema),
            "messages": [{"role": "user", "content": user}],
        }
        if self.effort:
            req["output_config"] = {"effort": self.effort}
        if self.fallbacks == "default" and self.model in _FALLBACK_MODELS:
            req["betas"] = [FALLBACK_BETA]
            req["fallbacks"] = "default"
        return req

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        prompt = system + "\n" + user
        try:
            egress.check_prompt(f"modell:{self.describe()}", prompt)
        except SecretLeakError as exc:
            raise AdapterError(f"Senden verweigert, Prompt nicht geheimnisfrei: {exc}") from None
        self.last_prompt = prompt
        if not self.available():
            raise AdapterUnavailable("Claude-Zugang fehlt: `ant auth login` oder ANTHROPIC_API_KEY setzen")
        client = self._get_client()
        req = self._request(system, user, schema)
        try:
            import anthropic
            errors: tuple[Any, ...] = (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                                       anthropic.CredentialsError, anthropic.NotFoundError, anthropic.RateLimitError,
                                       anthropic.APIStatusError, anthropic.APIConnectionError)
        except ImportError:                          # injected fake client in tests
            anthropic, errors = None, ()
        try:
            api = client.beta.messages if "betas" in req else client.messages
            resp = api.create(**req)
        except errors as exc:                        # most specific first; messages carry no prompt text
            if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                                anthropic.CredentialsError)):
                raise AdapterUnavailable("Claude-Anmeldung abgelaufen, ungültig oder ohne Berechtigung: "
                                         "`ant auth login` erneut ausführen") from None
            if isinstance(exc, anthropic.NotFoundError):
                raise AdapterUnavailable(f"Claude-Modell „{self.model}“ nicht gefunden") from None
            if isinstance(exc, anthropic.RateLimitError):
                raise AdapterError("Claude-Ratenlimit erreicht (HTTP 429)") from None
            if isinstance(exc, anthropic.APIStatusError):
                raise AdapterError(f"Claude HTTP {exc.status_code}") from None
            raise AdapterUnavailable("Claude-API nicht erreichbar") from None
        stop = getattr(resp, "stop_reason", None)
        if stop == "refusal":
            raise AdapterError("Claude hat die Anfrage abgelehnt (refusal)")
        if stop == "max_tokens":
            raise AdapterError("Claude-Antwort abgeschnitten (max_tokens)")
        text = "".join(getattr(b, "text", "") for b in getattr(resp, "content", []) or []
                       if getattr(b, "type", "") == "text")
        if not text.strip():
            raise AdapterError("Claude-Antwort ohne Text")
        return parse_json_content(text)
