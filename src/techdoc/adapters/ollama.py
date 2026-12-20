"""Local model through the Ollama HTTP API (default backend, data stays on site)."""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from .base import AdapterError, AdapterUnavailable, BaseAdapter

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


class OllamaAdapter(BaseAdapter):
    name = "ollama"

    def __init__(self, url: str = "http://localhost:11434", model: str = "qwen3:8b", timeout_s: float = 180,
                 temperature: float = 0, num_ctx: int = 8192, think: Any = False, trusted: bool = True) -> None:
        super().__init__()
        self.url, self.model, self.timeout = url.rstrip("/"), model, float(timeout_s)
        self.temperature, self.num_ctx, self.think = temperature, num_ctx, think
        self.trusted = trusted            # False: the server is not on this machine (egress.is_trusted_url)

    @property
    def leaves_machine(self) -> bool:
        return not self.trusted

    def describe(self) -> str:
        return f"ollama:{self.model}"

    def available(self) -> bool:
        try:
            r = httpx.get(f"{self.url}/api/tags", timeout=3)
            names = {m.get("name") for m in r.json().get("models", [])}
            return r.status_code == 200 and (self.model in names or f"{self.model}:latest" in names)
        except (httpx.HTTPError, ValueError):
            return False

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        self.last_prompt = system + "\n" + user
        body: dict[str, Any] = {
            "model": self.model, "stream": False, "format": schema,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if self.think is not None:
            body["think"] = self.think
        try:
            r = httpx.post(f"{self.url}/api/chat", json=body, timeout=self.timeout)
        except httpx.ConnectError as exc:
            raise AdapterUnavailable(f"Ollama nicht erreichbar unter {self.url}") from exc
        except httpx.TimeoutException as exc:
            raise AdapterError(f"Ollama-Zeitüberschreitung nach {self.timeout:.0f} s") from exc
        if r.status_code == 404:
            raise AdapterUnavailable(f"Modell {self.model} nicht installiert (ollama pull {self.model})")
        if r.status_code >= 400:
            raise AdapterError(f"Ollama HTTP {r.status_code}")
        try:
            content = r.json()["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise AdapterError("Ollama-Antwort ohne Inhalt") from exc
        return parse_json_content(content)


def parse_json_content(content: str) -> dict[str, Any]:
    text = _THINK.sub("", content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            raise AdapterError("Modellantwort ist kein JSON") from None
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            raise AdapterError("Modellantwort ist kein gültiges JSON") from exc
    if not isinstance(data, dict):
        raise AdapterError("Modellantwort ist kein JSON-Objekt")
    return data
