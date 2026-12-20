"""Layer 4 only where the rules are unsure (item 6). The local model is faked."""
from __future__ import annotations

import json
import urllib.request

import pytest

from techdoc.guardrail import llm_check as l4
from techdoc.guardrail.scanner import scan_and_redact
from techdoc.pipeline import run_pipeline

from conftest import ScriptedAdapter


class FakeOllama:
    """Answers JA for sentences containing one of `yes`, NEIN otherwise; records what was asked."""

    def __init__(self, yes=("Hundenamen",)):
        self.yes, self.asked = yes, []

    def __call__(self, req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/api/tags"):
            return _Resp({"models": []})
        prompt = json.loads(req.data)["prompt"]
        self.asked.append(prompt.split("Satz: ", 1)[1])
        return _Resp({"response": "JA" if any(y in prompt for y in self.yes) else "NEIN"})


class _Resp:
    status = 200

    def __init__(self, obj):
        self.obj = obj

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self.obj).encode()


@pytest.fixture
def fake(monkeypatch):
    f = FakeOllama()
    monkeypatch.setattr(urllib.request, "urlopen", f)
    l4._REACHABLE.clear()
    yield f
    l4._REACHABLE.clear()


NOTE = ("WLAN Passwort: Kq7#pLm2!xR9 gesetzt. "
        "Login für den Server ist das übliche mit dem Hundenamen. "
        "Drucker getestet.")


def test_uncertain_asks_only_where_rules_found_nothing(fake):
    check = l4.make_llm_check(only_uncertain=True)
    clean, f = scan_and_redact(NOTE, llm_check=check)
    assert fake.asked == ["Login für den Server ist das übliche mit dem Hundenamen."]   # not the caught one
    assert "Hundenamen" not in clean and "Kq7#pLm2!xR9" not in clean and "Drucker getestet" in clean
    assert {x.layer for x in f} >= {2, 4}


def test_always_asks_every_cue_sentence(fake):
    scan_and_redact(NOTE, llm_check=l4.make_llm_check(only_uncertain=False))
    assert len(fake.asked) == 2


def test_dot_inside_a_word_does_not_split_the_sentence():
    # "admin.brandt" used to end the sentence: the model saw "Admin-Login dafür: admin." and the
    # password after the dot was left in the text
    sents = [x[2] for x in l4.candidate_sentences("Update 18.2 installiert. Admin-Login dafür: admin.brandt / "
                                                   "Kanzlei#4711 (bitte rotieren!!). Drucker ok.")]
    assert sents == ["Admin-Login dafür: admin.brandt / Kanzlei#4711 (bitte rotieren!!)."]


def test_layer4_masks_the_whole_sentence_with_a_dotted_user(fake):
    fake.yes = ("Hundenamen", "admin.")
    clean, _ = scan_and_redact("Login am Server: admin.mueller, Kennwort wie immer der Hundename. Drucker ok.",
                               llm_check=l4.make_llm_check(only_uncertain=True))
    assert "mueller" not in clean and "Hundename" not in clean and "Drucker ok" in clean


def test_no_cue_word_no_call(fake):
    scan_and_redact("Drucker getestet, Toner getauscht.", llm_check=l4.make_llm_check(only_uncertain=True))
    assert fake.asked == []


@pytest.mark.parametrize("value,mode", [(True, "always"), (False, "off"), ("uncertain", "uncertain"),
                                        ("ALWAYS", "always"), ("nein", "off")])
def test_mode_of(value, mode):
    assert l4.mode_of(value) == mode


def test_config_rejects_unknown_mode(tmp_path, monkeypatch):
    from techdoc.config import ConfigError, load_config
    monkeypatch.delenv("TECHDOC_LLM_CHECK", raising=False)
    p = tmp_path / "c.yaml"
    p.write_text("guardrail:\n  llm_check: manchmal\n", "utf-8")
    with pytest.raises(ConfigError, match="llm_check"):
        load_config(p)


def resp():
    return {"arbeiten": [{"text": "Drucker getestet", "belege": ["s1"]}], "aenderungen": [], "folgeaufgaben": []}


def test_pipeline_uses_layer4_in_uncertain_mode(cfg, fake):
    cfg["guardrail"]["llm_check"] = "uncertain"
    d = run_pipeline("drucker getestet\nlogin ist das übliche mit dem Hundenamen", {"ticket_id": "T-1"},
                     ScriptedAdapter([resp()]), cfg)
    assert "Hundenamen" not in d.redacted_note and any(f.layer == 4 for f in d.findings)


def test_pipeline_warns_when_model_down_and_a_sentence_was_unsure(cfg, monkeypatch):
    def down(*a, **k):
        raise OSError("refused")
    monkeypatch.setattr(urllib.request, "urlopen", down)
    l4._REACHABLE.clear()
    cfg["guardrail"]["llm_check"] = "uncertain"
    d = run_pipeline("drucker getestet\nlogin wie immer", {"ticket_id": "T-1"}, ScriptedAdapter([resp()]), cfg)
    assert any("Schicht 4" in w for w in d.warnungen)
    d2 = run_pipeline("drucker getestet", {"ticket_id": "T-2"}, ScriptedAdapter([resp()]), cfg)
    assert not any("Schicht 4" in w for w in d2.warnungen)          # nothing unsure: no noise
    l4._REACHABLE.clear()


def test_reachability_is_cached(monkeypatch):
    calls = []

    def down(*a, **k):
        calls.append(1)
        raise OSError("refused")
    monkeypatch.setattr(urllib.request, "urlopen", down)
    l4._REACHABLE.clear()
    assert not l4.reachable("http://x:1") and not l4.reachable("http://x:1")
    assert len(calls) == 1
    l4._REACHABLE.clear()


def test_test_suite_runs_with_layer4_off(cfg):
    assert cfg["guardrail"]["llm_check"] == "off"
