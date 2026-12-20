"""Egress gate: every byte that leaves the process passes one checkpoint (egress.py).

Also covers the Claude adapter (fake client, no network, no credentials needed) and model
switching through config, environment and CLI. All secrets here are invented.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from techdoc import egress
from techdoc.adapters import AdapterError, AdapterUnavailable, ClaudeAdapter, OllamaAdapter, get_adapter
from techdoc.config import ConfigError, load_config
from techdoc.dynamics import DynamicsClient, WriteBlocked, append_audit
from techdoc.guardrail import RedactionContext, scan_and_redact
from techdoc.pipeline import approve, run_pipeline

from conftest import SCENARIOS, SECRET_CASES, CloudEchoAdapter, case_ids, read_all

FAKE_KEY = "sk-ant-api03-INVENTEDtestKEY0000000000000000000000000000"   # invented, never valid
S07 = next(c for c in SCENARIOS if c.id == "S07")


# ------------------------------------------------------------------ the gate itself
def test_clean_text_passes():
    egress.check("test", {"arbeiten": ["Drucker neu installiert", "Testdruck ok"]})


@pytest.mark.parametrize("text", ["Passwort: Sommer#2026!", "key sk-proj-InventedKey1234567890abcdef",
                                  "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3NzaC1yc2E\n-----END OPENSSH PRIVATE KEY-----"])
def test_secret_patterns_are_blocked_and_the_message_has_no_value(text):
    with pytest.raises(egress.EgressBlocked) as exc:
        egress.check("test", {"x": text})
    assert "Sommer#2026" not in str(exc.value) and "Invented" not in str(exc.value)


def test_a_secret_redacted_earlier_is_recognised_when_it_comes_back():
    ctx = RedactionContext()
    scan_and_redact("Kennwort lautet Blume7Haus", ctx)
    egress.check("test", "Blume", ctx)                     # a fragment shorter than the secret is fine
    with pytest.raises(egress.EgressBlocked, match="zuvor entfernt"):
        egress.check("test", "eintrag: Blume7Haus", ctx)    # unlabelled, only the fingerprint finds it


@pytest.mark.parametrize("env", ["ANTHROPIC_API_KEY", "OPENAI_COMPAT_API_KEY", "TECHDOC_FINGERPRINT_KEY"])
def test_own_credentials_never_leave(env, monkeypatch):
    monkeypatch.setenv(env, "plainwordsnoentropy-but-own-credential")
    with pytest.raises(egress.EgressBlocked, match="Zugangsdaten dieser Installation") as exc:
        egress.check("test", {"note": "der Wert ist plainwordsnoentropy-but-own-credential"})
    assert "plainwords" not in str(exc.value)


def test_own_credential_is_found_in_json_escaped_form(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ümlaut-schlüssel-ganz-geheim")
    with pytest.raises(egress.EgressBlocked):
        egress.check("test", {"x": "ümlaut-schlüssel-ganz-geheim"})


def test_short_env_values_are_not_treated_as_credentials(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")           # too short to be a real key: no false alarms
    egress.check("test", {"x": "x marks the spot"})


def test_fails_closed_when_a_check_breaks(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("detector crashed")
    monkeypatch.setattr(egress, "assert_clean", boom)
    audit = tmp_path / "audit.jsonl"
    with pytest.raises(egress.EgressBlocked, match="Prüfung fehlgeschlagen"):
        egress.check("dynamics", {"x": "harmlos"}, audit=audit)
    line = json.loads(audit.read_text(encoding="utf-8"))
    assert line["event"] == "egress_blocked" and line["sink"] == "dynamics"


def test_a_block_is_audited_with_types_only(tmp_path):
    audit = tmp_path / "audit.jsonl"
    with pytest.raises(egress.EgressBlocked):
        egress.check("modell:x", "Passwort: Sommer#2026!", audit=audit)
    text = audit.read_text(encoding="utf-8")
    assert "egress_blocked" in text and "PASSWORT" in text and "Sommer" not in text


# ------------------------------------------------------------------ every sink goes through it
@pytest.fixture
def spy(monkeypatch):
    seen: list[str] = []
    real = egress.check

    def recording(sink, data, ctx=None, **kw):
        seen.append(sink)
        return real(sink, data, ctx, **kw)
    monkeypatch.setattr(egress, "check", recording)
    return seen


def test_every_sink_calls_the_gate(cfg, spy):
    d = run_pipeline(S07.note, S07.ticket, CloudEchoAdapter(), cfg)
    approve(d, approver="Test", cfg=cfg)
    assert any(s.startswith("modell:") for s in spy), spy
    for sink in ("dynamics", "dynamics-datei", "audit"):
        assert sink in spy, (sink, spy)


def test_http_writeback_calls_the_gate(spy, monkeypatch, tmp_path):
    import httpx
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not send")))
    c = DynamicsClient({"dynamics": {"mode": "http", "url": "http://mock"}}, tmp_path)
    with pytest.raises(WriteBlocked, match="dynamics-http"):
        c.send({"msdyn_name": "T-1", "notiz": "Passwort: Sommer#2026!"})
    assert "dynamics-http" in spy


def test_audit_log_refuses_a_secret(tmp_path):
    with pytest.raises(WriteBlocked, match="Audit"):
        append_audit(tmp_path / "a.jsonl", {"approver": "Passwort: Sommer#2026!"})
    assert not (tmp_path / "a.jsonl").exists()


def test_a_blocked_model_prompt_falls_back_to_local_rules(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "drucker-im-flur-druckt-nicht")   # contrived: key text in the note
    ad = CloudEchoAdapter()
    d = run_pipeline("drucker-im-flur-druckt-nicht, treiber neu", {"ticket_id": "T-9", "kunde": "K", "techniker": "T"},
                     ad, cfg)
    assert ad.last_prompt is None                    # nothing was sent
    assert "Fallback" in d.adapter and any("Nicht an das Modell gesendet" in w for w in d.warnungen)
    assert "egress_blocked" in read_all(tmp_path)


@pytest.mark.parametrize("mode", ["text", "ids"])
@pytest.mark.parametrize("case", SCENARIOS + SECRET_CASES, ids=case_ids(SCENARIOS + SECRET_CASES))
def test_no_false_blocks_on_any_input(case, mode, cfg):
    """The gate must not stop the cloud model on ordinary (already redacted) inputs."""
    cfg["pipeline"]["quote_mode"] = mode
    d = run_pipeline(case.note, case.ticket, CloudEchoAdapter(), cfg)
    assert not any("Nicht an das Modell gesendet" in w for w in d.warnungen), case.id


# ------------------------------------------------------------------ remote Ollama, layer 4
@pytest.mark.parametrize("url,trusted", [("http://localhost:11434", True), ("http://127.0.0.1:11434", True),
                                         ("http://ollama:11434", True), ("http://host.docker.internal:11434", True),
                                         ("http://10.0.0.5:11434", False), ("https://llm.example.com", False)])
def test_trusted_hosts(url, trusted):
    assert egress.is_trusted_url(url) is trusted


def test_operator_can_list_an_on_site_server():
    assert egress.is_trusted_url("http://gpu01.intern:11434", {"egress": {"trusted_hosts": ["gpu01.intern"]}})


def test_remote_ollama_is_treated_as_leaving_the_machine():
    cfg = load_config(overrides={"ollama": {"url": "http://10.0.0.5:11434"}})
    assert get_adapter(cfg, "ollama").leaves_machine
    assert not get_adapter(load_config(), "ollama").leaves_machine


def test_layer4_never_sends_raw_sentences_to_a_remote_server(cfg, monkeypatch):
    from techdoc.guardrail import llm_check as l4
    monkeypatch.setattr(l4, "make_llm_check", lambda *a, **k: (_ for _ in ()).throw(AssertionError("layer 4 ran")))
    monkeypatch.setattr(l4, "reachable", lambda url, ttl_s=60: True)
    cfg["guardrail"]["llm_check"] = "always"
    cfg["ollama"]["url"] = "http://10.0.0.5:11434"
    d = run_pipeline(S07.note, S07.ticket, None, cfg)
    assert any("Schicht 4" in w and "nicht ausgeführt" in w for w in d.warnungen)


# ------------------------------------------------------------------ Claude adapter (fake client)
class FakeMessages:
    def __init__(self, reply: str = '{"arbeiten": [], "aenderungen": [], "folgeaufgaben": []}',
                 stop: str = "end_turn", exc: Exception | None = None) -> None:
        self.reply, self.stop, self.exc, self.requests = reply, stop, exc, []

    def create(self, **req):
        self.requests.append(req)
        if self.exc:
            raise self.exc
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="thinking", thinking=""),
                                                                SimpleNamespace(type="text", text=self.reply)])


def _fake(**kw):
    m = FakeMessages(**kw)
    return SimpleNamespace(messages=m, beta=SimpleNamespace(messages=m)), m


def test_claude_request_shape():
    client, m = _fake()
    ad = ClaudeAdapter(client=client)
    assert ad.generate_json("SYS", "Notiz: Drucker", {"type": "object"}) == {"arbeiten": [], "aenderungen": [],
                                                                            "folgeaufgaben": []}
    req = m.requests[0]
    assert req["model"] == "claude-opus-5-5" and req["output_config"] == {"effort": "medium"}
    assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    assert "temperature" not in req and "thinking" not in req      # rejected on current models
    assert req["messages"] == [{"role": "user", "content": "Notiz: Drucker"}]


def test_claude_model_without_fallbacks_uses_the_plain_endpoint():
    client, m = _fake()
    ClaudeAdapter(model="claude-haiku-5-5", effort="low", client=client).generate_json("S", "U", {})
    assert "betas" not in m.requests[0] and "fallbacks" not in m.requests[0]
    assert m.requests[0]["output_config"] == {"effort": "low"}


def test_claude_never_receives_a_secret():
    client, m = _fake()
    with pytest.raises(AdapterError, match="Senden verweigert"):
        ClaudeAdapter(client=client).generate_json("S", "Passwort: Sommer#2026!", {})
    assert m.requests == []


def test_claude_never_receives_its_own_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    client, m = _fake()
    with pytest.raises(AdapterError):
        ClaudeAdapter(client=client).generate_json("S", f"notiz {FAKE_KEY}", {})
    assert m.requests == []


@pytest.mark.parametrize("stop,match", [("refusal", "abgelehnt"), ("max_tokens", "abgeschnitten")])
def test_claude_stop_reasons(stop, match):
    client, _ = _fake(stop=stop)
    with pytest.raises(AdapterError, match=match):
        ClaudeAdapter(client=client).generate_json("S", "U", {})


def _api_error(cls, status):
    import anthropic
    import httpx2
    return getattr(anthropic, cls)("detail text", body=None,
                                   response=httpx2.Response(status, request=httpx2.Request("POST", "https://x/v1/messages")))


@pytest.mark.parametrize("cls,status,kind,match", [
    ("AuthenticationError", 401, AdapterUnavailable, "Anmeldung"),
    ("NotFoundError", 404, AdapterUnavailable, "nicht gefunden"),
    ("RateLimitError", 429, AdapterError, "429"),
    ("InternalServerError", 500, AdapterError, "HTTP 500"),
])
def test_claude_errors_are_mapped_without_echoing_details(cls, status, kind, match):
    pytest.importorskip("anthropic")
    client, _ = _fake(exc=_api_error(cls, status))
    with pytest.raises(kind, match=match) as exc:
        ClaudeAdapter(client=client).generate_json("S", "U", {})
    assert "detail text" not in str(exc.value)


@pytest.mark.parametrize("mode", ["text", "ids"])
def test_claude_in_the_pipeline_gets_pseudonymised_redacted_input(cfg, mode):
    cfg["pipeline"]["quote_mode"] = mode
    client, m = _fake()
    d = run_pipeline(S07.note, S07.ticket, ClaudeAdapter(client=client), cfg)
    sent = json.dumps(m.requests, ensure_ascii=False)
    for s in S07.secrets:
        assert s not in sent
    assert S07.ticket["kunde"] not in sent                       # customer name pseudonymised
    assert d.adapter == "claude:claude-opus-5-5"                 # sent, not refused and no fallback


@pytest.mark.parametrize("case", SCENARIOS + SECRET_CASES, ids=case_ids(SCENARIOS + SECRET_CASES))
def test_claude_adapter_sends_every_input_in_ids_mode(case, cfg):
    """The adapter's own pre-send check must not refuse ordinary prompts either (piece markers)."""
    cfg["pipeline"]["quote_mode"] = "ids"
    client, m = _fake()
    run_pipeline(case.note, case.ticket, ClaudeAdapter(client=client), cfg)
    assert m.requests, case.id


# ------------------------------------------------------------------ switching models
def test_model_switch_through_config_and_env(monkeypatch):
    assert get_adapter(load_config(overrides={"claude": {"model": "claude-sonnet-5-5"}}), "claude").model == "claude-sonnet-5-5"
    monkeypatch.setenv("TECHDOC_CLAUDE_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("TECHDOC_CLAUDE_EFFORT", "off")
    ad = get_adapter(load_config(), "claude")
    assert ad.model == "claude-haiku-5-5" and ad.effort is None
    monkeypatch.setenv("TECHDOC_ADAPTER", "claude")
    assert isinstance(get_adapter(load_config()), ClaudeAdapter)


def test_cli_model_option(monkeypatch):
    from techdoc.cli import _cfg
    assert _cfg("claude", "claude-sonnet-5-5")["claude"]["model"] == "claude-sonnet-5-5"
    assert _cfg("ollama", "gpt-oss:20b")["ollama"]["model"] == "gpt-oss:20b"
    assert get_adapter(_cfg("openai_compat", "mistral-small"))  .model == "mistral-small"
    import typer
    with pytest.raises(typer.BadParameter):
        _cfg("rule_based", "x")


def test_claude_unavailable_without_credentials(monkeypatch, tmp_path):
    _no_claude_env(monkeypatch, tmp_path)
    ad = ClaudeAdapter()
    assert not ad.available()
    with pytest.raises(AdapterUnavailable, match="ant auth login"):
        ad.generate_json("S", "U", {})
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    assert ad.available()


@pytest.mark.parametrize("section,key", [("claude", "api_key"), ("azure", "key"), ("ollama", "token")])
def test_a_key_in_the_config_file_is_refused(section, key):
    with pytest.raises(ConfigError, match="Umgebungsvariablen") as exc:
        load_config(overrides={section: {key: FAKE_KEY}})
    assert FAKE_KEY not in str(exc.value)


def test_bad_effort_is_refused():
    with pytest.raises(ConfigError, match="claude.effort"):
        load_config(overrides={"claude": {"effort": "turbo"}})


def test_ollama_adapter_default_is_local():
    assert not OllamaAdapter().leaves_machine
    assert OllamaAdapter(trusted=False).leaves_machine


# ------------------------------------------------------------------ fix 2: is the Claude sign-in really usable?
def _no_claude_env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_IDENTITY_TOKEN",
              "ANTHROPIC_IDENTITY_TOKEN_FILE", "ANTHROPIC_FEDERATION_RULE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "none"))


def test_an_empty_or_broken_profile_folder_is_not_a_sign_in(monkeypatch, tmp_path):
    pytest.importorskip("anthropic")
    _no_claude_env(monkeypatch, tmp_path)
    (tmp_path / "none").mkdir()                        # the folder alone used to count as "available"
    assert not ClaudeAdapter().available()
    (tmp_path / "none" / "configs").mkdir()
    (tmp_path / "none" / "configs" / "default.json").write_text("{kaputt", encoding="utf-8")
    assert not ClaudeAdapter().available()
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "invented-token-value-123")
    assert ClaudeAdapter().available()


class FakeModels:
    def __init__(self, exc=None):
        self.exc, self.calls = exc, []

    def retrieve(self, model):
        self.calls.append(model)
        if self.exc:
            raise self.exc
        return SimpleNamespace(id=model)


@pytest.mark.parametrize("exc,ok,match", [
    (None, True, "gültig"),
    (("AuthenticationError", 401), False, "abgelaufen"),
    (("PermissionDeniedError", 403), False, "Berechtigung"),
    (("NotFoundError", 404), False, "nicht gefunden"),
    (("InternalServerError", 500), False, "HTTP 500"),
])
def test_verify_tells_a_valid_from_an_expired_sign_in(exc, ok, match, monkeypatch):
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    models = FakeModels(_api_error(*exc) if exc else None)
    client, msgs = _fake()
    client.models = models
    got, why = ClaudeAdapter(model="claude-sonnet-5-5", client=client).verify()
    assert got is ok and match in why
    assert models.calls == ["claude-sonnet-5-5"] and msgs.requests == []    # free check, no prompt sent


def test_verify_without_credentials_makes_no_request(monkeypatch, tmp_path):
    pytest.importorskip("anthropic")
    _no_claude_env(monkeypatch, tmp_path)
    ok, why = ClaudeAdapter().verify()
    assert not ok and "ant auth login" in why


def test_missing_credentials_at_send_time_are_reported_as_sign_in_problem(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    client, _ = _fake(exc=anthropic.CredentialsError("token expired"))
    with pytest.raises(AdapterUnavailable, match="ant auth login"):
        ClaudeAdapter(client=client).generate_json("S", "U", {})


def test_cli_check_runs_the_live_check_for_cloud_models(monkeypatch):
    from typer.testing import CliRunner
    from techdoc import cli
    monkeypatch.setattr(ClaudeAdapter, "available", lambda self: True)
    monkeypatch.setattr(ClaudeAdapter, "verify", lambda self: (False, "Anmeldung abgelaufen oder ungültig"))
    out = CliRunner().invoke(cli.app, ["check"]).output
    line = next(ln for ln in out.splitlines() if ln.strip().startswith("claude"))
    assert "nicht verfügbar" in line and "abgelaufen" in line


# ------------------------------------------------------------------ fix 3: credentials found by name
@pytest.mark.parametrize("name", ["MISTRAL_API_KEY", "HF_TOKEN", "MY_SERVICE_SECRET", "DB_PASSWORD",
                                  "AWS_SECRET_ACCESS_KEY", "SQL_CONNECTION_STRING", "GITLAB_PAT"])
def test_any_credential_variable_is_protected_by_its_name(name, monkeypatch):
    monkeypatch.setenv(name, "plain-words-but-a-credential")
    with pytest.raises(egress.EgressBlocked, match="Zugangsdaten dieser Installation"):
        egress.check("test", {"x": "wert plain-words-but-a-credential"})


def test_working_directory_and_ordinary_variables_are_not_credentials(monkeypatch):
    monkeypatch.setenv("PWD", "/home/techniker/projekte")
    monkeypatch.setenv("TECHDOC_LANGUAGE", "deutsch-ausfuehrlich")
    egress.check("test", {"x": "Pfad /home/techniker/projekte, Sprache deutsch-ausfuehrlich"})


def test_a_renamed_azure_key_is_protected(monkeypatch):
    monkeypatch.setenv("AZ_OPENAI_CRED", "azure-key-under-a-new-name")
    cfg = load_config(overrides={"azure": {"key_env": "AZ_OPENAI_CRED"}})
    get_adapter(cfg, "azure")                                   # registers the configured name
    with pytest.raises(egress.EgressBlocked):
        egress.check("test", {"x": "azure-key-under-a-new-name"})


def test_extra_names_from_the_config(monkeypatch):
    monkeypatch.setenv("LIZENZSERVER_ZUGANG", "lizenz-zugang-geheim-42")
    get_adapter(load_config(overrides={"egress": {"credential_env": ["LIZENZSERVER_ZUGANG"]}}), "rule_based")
    with pytest.raises(egress.EgressBlocked):
        egress.check("test", "lizenz-zugang-geheim-42")
    with pytest.raises(ConfigError, match="credential_env"):
        load_config(overrides={"egress": {"credential_env": "LIZENZSERVER_ZUGANG"}})


# ------------------------------------------------------------------ fix 7: one masking switch for every external model
def test_masking_setting_lives_under_egress_and_the_old_place_still_works(tmp_path):
    assert load_config()["egress"]["pseudonymize_personal_data"] is True
    assert load_config(overrides={"egress": {"pseudonymize_personal_data": False}})["egress"]["pseudonymize_personal_data"] is False
    legacy_file = tmp_path / "old_config.yaml"                 # a config written before the move
    legacy_file.write_text("adapter: rule_based\nazure:\n  pseudonymize_personal_data: false\n", encoding="utf-8")
    old = load_config(legacy_file)
    assert old["egress"]["pseudonymize_personal_data"] is False and "pseudonymize_personal_data" not in old["azure"]
    plain = tmp_path / "minimal.yaml"
    plain.write_text("adapter: rule_based\n", encoding="utf-8")
    assert load_config(plain)["egress"]["pseudonymize_personal_data"] is True      # default: on
    with pytest.raises(ConfigError, match="pseudonymize_personal_data"):
        load_config(overrides={"egress": {"pseudonymize_personal_data": "vielleicht"}})


def test_claude_and_a_remote_ollama_get_masked_input_too(cfg):
    from conftest import EchoAdapter

    class RemoteEcho(EchoAdapter):           # a model on another server, not a cloud API
        leaves_machine = True

    s02 = next(c for c in SCENARIOS if c.id == "S02")
    for ad in (RemoteEcho(), CloudEchoAdapter()):
        run_pipeline(s02.note, s02.ticket, ad, cfg)
        assert "a.yilmaz@berger-partner.de" not in ad.last_prompt and "[EMAIL_1]" in ad.last_prompt
    local = EchoAdapter()
    run_pipeline(s02.note, s02.ticket, local, cfg)
    assert "a.yilmaz@berger-partner.de" in local.last_prompt          # stays on this machine: unchanged
