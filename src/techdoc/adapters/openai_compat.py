"""Cloud / server backends with an OpenAI-compatible chat API.

- AzureOpenAIAdapter: Azure OpenAI deployment in an EU region (cloud plan)
- OpenAICompatibleAdapter: any OpenAI-compatible server, e.g. vLLM in a Proxmox VM

Hard rule: the prompt passes the egress gate (egress.check) before it is sent.
Sending a secret to an external API counts as a leak, so the call is refused.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

from .. import egress
from ..guardrail import SecretLeakError
from .base import AdapterError, AdapterUnavailable, BaseAdapter
from .ollama import parse_json_content


class OpenAICompatibleAdapter(BaseAdapter):
    name = "openai_compat"
    is_cloud = True

    def __init__(self, base_url: str, api_key: str, model: str, timeout_s: float = 60,
                 extra_headers: dict[str, str] | None = None, query: dict[str, str] | None = None) -> None:
        super().__init__()
        self.base_url, self.api_key, self.model = base_url.rstrip("/"), api_key, model
        self.timeout, self.extra_headers, self.query = float(timeout_s), extra_headers or {}, query or {}

    def describe(self) -> str:
        return f"{self.name}:{self.model}"

    def _endpoint(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", **self.extra_headers}

    def available(self) -> bool:
        return bool(self.base_url and self.api_key)

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        prompt = system + "\n" + user
        try:
            egress.check_prompt(f"modell:{self.describe()}", prompt)
        except SecretLeakError as exc:
            raise AdapterError(f"Senden verweigert, Prompt nicht geheimnisfrei: {exc}") from None
        self.last_prompt = prompt
        if not self.available():
            raise AdapterUnavailable("Cloud-Zugangsdaten fehlen (Umgebungsvariablen)")
        body = {
            "model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system + "\nAntworte als JSON nach diesem Schema: "
                          + str(schema)}, {"role": "user", "content": user}],
        }
        try:
            r = httpx.post(self._endpoint(), params=self.query, headers=self._headers(), json=body, timeout=self.timeout)
        except httpx.ConnectError as exc:
            raise AdapterUnavailable("Cloud-Endpunkt nicht erreichbar") from exc
        except httpx.TimeoutException as exc:
            raise AdapterError("Cloud-Zeitüberschreitung") from exc
        if r.status_code in (401, 403):
            raise AdapterUnavailable(f"Cloud-Authentifizierung fehlgeschlagen (HTTP {r.status_code})")
        if r.status_code == 429:
            raise AdapterError("Cloud-Ratenlimit erreicht (HTTP 429)")
        if r.status_code >= 400:
            raise AdapterError(f"Cloud HTTP {r.status_code}")
        try:
            content = r.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AdapterError("Cloud-Antwort ohne Inhalt") from exc
        return parse_json_content(content)


class AzureOpenAIAdapter(OpenAICompatibleAdapter):
    name = "azure"

    def __init__(self, endpoint: str, api_key: str, deployment: str, api_version: str = "2024-10-21",
                 timeout_s: float = 60) -> None:
        super().__init__(base_url=endpoint, api_key=api_key, model=deployment, timeout_s=timeout_s,
                         query={"api-version": api_version})

    def _endpoint(self) -> str:
        return f"{self.base_url}/openai/deployments/{self.model}/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {"api-key": self.api_key}

    @classmethod
    def from_env(cls, cfg: dict[str, Any]) -> "AzureOpenAIAdapter":
        return cls(endpoint=os.environ.get(cfg["endpoint_env"], ""), api_key=os.environ.get(cfg["key_env"], ""),
                   deployment=os.environ.get(cfg["deployment_env"], ""), api_version=cfg.get("api_version", "2024-10-21"),
                   timeout_s=cfg.get("timeout_s", 60))
