"""Phase 3: adapters, retry -> fallback, cloud pre-send gate, DSGVO pseudonymisation."""
from __future__ import annotations

import json

import httpx
import pytest

from techdoc.adapters import (AdapterError, AdapterUnavailable, AzureOpenAIAdapter, OllamaAdapter,
                              RuleBasedAdapter, get_adapter)
from techdoc.adapters.ollama import parse_json_content
from techdoc.pipeline import run_pipeline

from conftest import SCENARIOS, ScriptedAdapter

S02 = next(c for c in SCENARIOS if c.id == "S02")
GOOD = {"arbeiten": [{"text": "Outlook und Teams eingerichtet", "quelle": "outlook + teams eingerichtet"}],
        "aenderungen": [], "folgeaufgaben": []}


class _R:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


def test_factory(cfg):
    assert isinstance(get_adapter(cfg, "rule_based"), RuleBasedAdapter)
    assert isinstance(get_adapter(cfg, "ollama"), OllamaAdapter)
    assert isinstance(get_adapter(cfg, "azure"), AzureOpenAIAdapter)
    with pytest.raises(ValueError):
        get_adapter(cfg, "gpt-99")


def test_rule_based_is_deterministic():
    a = RuleBasedAdapter()
    assert a.extract(S02.note) == a.extract(S02.note)


@pytest.mark.parametrize("content", [
    json.dumps(GOOD), "<think>hm</think>" + json.dumps(GOOD), "```json\n" + json.dumps(GOOD) + "\n```",
    "Hier ist das Ergebnis: " + json.dumps(GOOD) + " Fertig.",
])
def test_parse_json_content_variants(content):
    assert parse_json_content(content)["arbeiten"][0]["text"] == "Outlook und Teams eingerichtet"


@pytest.mark.parametrize("content", ["kein json", "[1,2,3]", "{kaputt"])
def test_parse_json_content_rejects(content):
    with pytest.raises(AdapterError):
        parse_json_content(content)


def test_ollama_adapter_request_and_errors(monkeypatch):
    sent = {}

    def ok(url, json=None, timeout=None):
        sent.update(json)
        return _R(200, {"message": {"content": __import__("json").dumps(GOOD)}})
    monkeypatch.setattr(httpx, "post", ok)
    a = OllamaAdapter(model="qwen3:8b")
    assert a.generate_json("sys", "user", {"type": "object"}) == GOOD
    assert sent["format"] == {"type": "object"} and sent["think"] is False and sent["options"]["temperature"] == 0

    monkeypatch.setattr(httpx, "post", lambda *a, **k: _R(404))
    with pytest.raises(AdapterUnavailable):
        a.generate_json("s", "u", {})
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _R(500))
    with pytest.raises(AdapterError):
        a.generate_json("s", "u", {})

    def refused(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", refused)
    with pytest.raises(AdapterUnavailable):
        a.generate_json("s", "u", {})

    def slow(*a, **k):
        raise httpx.ReadTimeout("slow")
    monkeypatch.setattr(httpx, "post", slow)
    with pytest.raises(AdapterError):
        a.generate_json("s", "u", {})


def test_retry_once_then_success(cfg):
    ad = ScriptedAdapter([{"arbeiten": "kaputt"}, GOOD])
    ad.responses[0] = {"arbeiten": 42}
    d = run_pipeline(S02.note, S02.ticket, ad, cfg)
    assert ad.calls == 2 and not d.manuell_pruefen
    assert any("zweiten Versuch" in w for w in d.warnungen)
    assert "Deine letzte Antwort war ungültig" in ad.last_prompt


def test_two_failures_fall_back_to_rules(cfg):
    ad = ScriptedAdapter([AdapterError("kaputt"), AdapterError("wieder kaputt")])
    d = run_pipeline(S02.note, S02.ticket, ad, cfg)
    assert ad.calls == 2 and d.manuell_pruefen and "Fallback" in d.adapter and d.bericht.arbeiten


def test_unavailable_falls_back_immediately(cfg):
    ad = ScriptedAdapter([AdapterUnavailable("Ollama nicht erreichbar")])
    d = run_pipeline(S02.note, S02.ticket, ad, cfg)
    assert ad.calls == 1 and d.manuell_pruefen and d.bericht.arbeiten


def test_real_ollama_down_falls_back(cfg):
    ad = OllamaAdapter(url="http://127.0.0.1:9", timeout_s=2)
    d = run_pipeline(S02.note, S02.ticket, ad, cfg)
    assert d.manuell_pruefen and any("nicht verfügbar" in w for w in d.warnungen)


def test_azure_refuses_prompt_with_secret(monkeypatch):
    def must_not_send(*a, **k):
        raise AssertionError("HTTP call must not happen")
    monkeypatch.setattr(httpx, "post", must_not_send)
    a = AzureOpenAIAdapter("https://x.openai.azure.com", "key", "dep")
    with pytest.raises(AdapterError, match="verweigert"):
        a.generate_json("sys", "Passwort: Cloud!Leak#77", {})
    assert a.last_prompt is None


def test_azure_request_shape_and_errors(monkeypatch):
    seen = {}

    def ok(url, params=None, headers=None, json=None, timeout=None):
        seen.update(url=url, params=params, headers=headers)
        return _R(200, {"choices": [{"message": {"content": __import__("json").dumps(GOOD)}}]})
    monkeypatch.setattr(httpx, "post", ok)
    a = AzureOpenAIAdapter("https://x.openai.azure.com/", "k", "gpt4o", api_version="2024-10-21")
    assert a.generate_json("s", "u", {}) == GOOD
    assert seen["url"].endswith("/openai/deployments/gpt4o/chat/completions")
    assert seen["params"] == {"api-version": "2024-10-21"} and seen["headers"] == {"api-key": "k"}
    for status, exc in ((401, AdapterUnavailable), (429, AdapterError), (503, AdapterError)):
        monkeypatch.setattr(httpx, "post", lambda *a, s=status, **k: _R(s))
        with pytest.raises(exc):
            a.generate_json("s", "u", {})
    assert not AzureOpenAIAdapter("", "", "").available()


class _CloudSpy(ScriptedAdapter):
    is_cloud = True


def test_cloud_gets_pseudonymised_input_and_names_come_back(cfg):
    resp = {"arbeiten": [{"text": "MFA-Einrichtung mit Fr. [PERSON_3] durchgeführt",
                          "quelle": "mfa einrichtung mit ihr zusammen gemacht"}],
            "aenderungen": [{"text": "M365-Konto [EMAIL_1] angelegt",
                             "quelle": "M365 konto angelegt ([EMAIL_1])"}], "folgeaufgaben": []}
    ad = _CloudSpy([resp])
    d = run_pipeline(S02.note, S02.ticket, ad, cfg)
    assert "a.yilmaz@berger-partner.de" not in ad.last_prompt and "Yilmaz" not in ad.last_prompt
    assert "Kanzlei Berger & Partner" not in ad.last_prompt
    assert "[EMAIL_1]" in ad.last_prompt
    texts = " ".join(e.text for e in d.bericht.aenderungen)
    assert "a.yilmaz@berger-partner.de" in texts


def test_cloud_pseudonymisation_can_be_disabled(cfg):
    cfg["egress"]["pseudonymize_personal_data"] = False
    ad = _CloudSpy([GOOD])
    run_pipeline(S02.note, S02.ticket, ad, cfg)
    assert "a.yilmaz@berger-partner.de" in ad.last_prompt


def test_empty_input_skips_model(cfg):
    ad = ScriptedAdapter([GOOD])
    d = run_pipeline("", {"ticket_id": "T-1"}, ad, cfg)
    assert ad.calls == 0 and d.manuell_pruefen and d.bericht.arbeiten == []
