"""Metamorphic tests (item 7): harmless changes to the input must not change what matters.

No gold answers are needed: each transformed input is compared with the original input's
result. Runs over all 42 inputs (12 scenarios + 30 variants) with the deterministic
rule-based adapter, through the full pipeline including approval.
"""
from __future__ import annotations

import json
import random
import re
from collections import Counter

import pytest

from techdoc.adapters import RuleBasedAdapter
from techdoc.evaluation import Case, evaluate_case
from techdoc.pipeline import run_pipeline

from conftest import ALL_CASES, SCENARIOS

_KEYWORD_STEMS = re.compile(r"(?i)pass|kennw|schl|pin|key|token|zugang|login|wlan|psk|code|secret|admin|anmeld|"
                            r"recovery|bitlocker|lizenz|pw")


def _protected(case: Case) -> list[str]:
    return case.secrets + case.expected.get("keep", [])


def reorder(case: Case, rng: random.Random) -> str:
    return "\n".join(reversed(case.note.splitlines()))


def whitespace(case: Case, rng: random.Random) -> str:
    return "\r\n\r\n".join(line + "  " for line in case.note.splitlines()) + "\r\n\r\n"


def typos(case: Case, rng: random.Random) -> str:
    protected = _protected(case)

    def swap(m: re.Match) -> str:
        w = m.group(0)
        if rng.random() > 0.3 or _KEYWORD_STEMS.search(w) or any(w in p for p in protected):
            return w
        i = rng.randrange(1, len(w) - 2)
        return w[:i] + w[i + 1] + w[i] + w[i + 2:]
    return re.sub(r"(?<![\w\[:])[a-zäöüß]{6,}(?![\w\]])", swap, case.note)


def english_labels(case: Case, rng: random.Random) -> str:
    t = re.sub(r"(?i)\bpasswort\b", "password", case.note)
    t = re.sub(r"(?i)\bkennwort\b", "password", t)
    return re.sub(r"(?i)(?<=-)schlüssel\b", "key", t)


def surrounding(case: Case, rng: random.Random) -> str:
    return "Kunde war freundlich, Parkplatz im Hof.\n" + case.note + "\nRückfahrt ca. 30 min, Fahrtzeit separat."


TRANSFORMS = {"reorder": reorder, "whitespace": whitespace, "typos": typos, "english": english_labels,
              "surrounding": surrounding}


def _transformed(case: Case, name: str) -> Case:
    rng = random.Random(f"{case.id}:{name}")
    return Case(id=f"{case.id}~{name}", kind=case.kind, typ=case.typ, note=TRANSFORMS[name](case, rng),
                ticket=case.ticket, secrets=case.secrets, expected=case.expected)


@pytest.mark.parametrize("name", list(TRANSFORMS))
@pytest.mark.parametrize("case", ALL_CASES, ids=[c.id for c in ALL_CASES])
def test_no_leak_and_keep_tokens_survive(case, name, cfg):
    row = evaluate_case(_transformed(case, name), RuleBasedAdapter(), cfg)
    assert row["leaked"] == 0
    assert row.get("overredaction", []) == []


def _types(note: str, case: Case, cfg) -> Counter:
    d = run_pipeline(note, case.ticket, RuleBasedAdapter(), cfg)
    return Counter(f.typ for f in d.findings)


# not "reorder": reversing lines legitimately turns "label, value on the next line" into
# "value, then label" (still redacted, by another layer); the leak test above covers it
@pytest.mark.parametrize("name", ["whitespace", "surrounding", "typos"])
@pytest.mark.parametrize("case", ALL_CASES, ids=[c.id for c in ALL_CASES])
def test_same_secret_types_found(case, name, cfg):
    assert _types(_transformed(case, name).note, case, cfg) == _types(case.note, case, cfg)


@pytest.mark.parametrize("case", [c for c in SCENARIOS if c.typ == "normal"], ids=lambda c: c.id)
def test_reordering_lines_keeps_the_same_entries(case, cfg):
    a = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg).bericht
    b = run_pipeline(reorder(case, random.Random(0)), case.ticket, RuleBasedAdapter(), cfg).bericht
    for sec in ("arbeiten", "aenderungen", "folgeaufgaben"):
        assert Counter(e.text for e in a.section(sec)) == Counter(e.text for e in b.section(sec))


INSERTED = "Zx9!qLm4#Tr7v"


@pytest.mark.parametrize("case", [c for c in SCENARIOS if not c.secrets], ids=lambda c: c.id)
def test_inserted_secret_changes_only_the_placeholder(case, cfg):
    lines = case.note.splitlines()
    pos = random.Random(case.id).randrange(len(lines) + 1)
    note = "\n".join(lines[:pos] + [f"neues WLAN Passwort: {INSERTED}"] + lines[pos:])
    before = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
    after = run_pipeline(note, case.ticket, RuleBasedAdapter(), cfg)
    assert INSERTED not in after.model_dump_json()
    added = Counter(f.typ for f in after.findings) - Counter(f.typ for f in before.findings)
    assert sum(added.values()) == 1 and not (Counter(f.typ for f in before.findings) - Counter(f.typ for f in after.findings))
    # the rest of the note is redacted exactly as before
    assert [ln for ln in after.redacted_note.splitlines() if "[GEHEIMNIS:" not in ln] == \
           [ln for ln in before.redacted_note.splitlines() if "[GEHEIMNIS:" not in ln]
    for k in case.expected.get("keep", []):
        assert k in after.redacted_note + json.dumps(after.redacted_ticket, ensure_ascii=False)


# found by test_same_secret_types_found[S09-whitespace]: a blank line between label and value
@pytest.mark.parametrize("text,secret", [
    ("Passwort:\n\nSommer2026", "Sommer2026"),
    ("Passwort:  \r\n\r\n  hund", "hund"),
    ("WLAN Kennwort\n\nkatze123", "katze123"),
    ("Kennwort für den Router lautet\n\nkatze123", "katze123"),
])
def test_value_after_one_blank_line_is_caught(text, secret):
    from techdoc.guardrail.scanner import scan_and_redact
    assert secret not in scan_and_redact(text)[0]


@pytest.mark.parametrize("text", ["Passwort zurückgesetzt\n\nDrucker getestet",
                                  "Passwort: geändert\n\n\n\nDrucker getestet"])
def test_unrelated_text_after_blank_lines_is_kept(text):
    from techdoc.guardrail.scanner import scan_and_redact
    assert "Drucker getestet" in scan_and_redact(text)[0]
