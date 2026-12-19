"""Phase 4a: at most three German follow-up questions, only when a fact is missing."""
from __future__ import annotations

import pytest

from techdoc.adapters import RuleBasedAdapter
from techdoc.models import Bericht, Eintrag, Finding, Ticket
from techdoc.pipeline import run_pipeline
from techdoc.questions import QUESTIONS, generate

from conftest import ALL_CASES, SCENARIOS, case_ids


@pytest.mark.parametrize("case", SCENARIOS, ids=case_ids(SCENARIOS))
def test_expected_questions(case, cfg):
    d = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
    assert {q.regel for q in d.rueckfragen} == set(case.expected["rueckfragen"])


@pytest.mark.parametrize("case", ALL_CASES, ids=case_ids(ALL_CASES))
def test_at_most_three_german_questions(case, cfg):
    d = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
    assert len(d.rueckfragen) <= 3
    for q in d.rueckfragen:
        assert q.frage.endswith("?") and q.frage in {v[1] for v in QUESTIONS.values()}
    prios = [q.prioritaet for q in d.rueckfragen]
    assert prios == sorted(prios)


def test_every_question_is_german():
    german = ("Sie", "Welche", "Was", "Ist", "Von", "Wurden", "Im")
    assert all(text.split()[0] in german for _, text in QUESTIONS.values())


def test_complete_note_gets_zero_questions():
    t = Ticket(ticket_id="T", kategorie="Störung", beschreibung="Drucker druckt nicht")
    b = Bericht(ticket_id="T", arbeiten=[Eintrag(text="Treiber neu installiert", quelle="x")])
    assert generate("treiber neu inst., testdruck ok, 09:00-09:30", t, b, []) == []


def test_all_rules_fire_and_are_capped():
    t = Ticket(ticket_id="T", kategorie="Störung", beschreibung="Switch defekt")
    b = Bericht(ticket_id="T", folgeaufgaben=[Eintrag(text="nochmal schauen", quelle="nochmal schauen")])
    qs = generate("switch getauscht, nochmal schauen", t, b, [Finding(typ="PASSWORT", layer=2)], max_questions=10)
    assert [q.regel for q in qs] == ["geheimnis", "keine_arbeiten", "geloest", "zeit", "seriennummer", "vage_folgeaufgabe"]
    assert len(generate("switch getauscht", t, b, [Finding(typ="PASSWORT", layer=2)])) == 3
    assert generate("switch getauscht", t, b, [], max_questions=0) == []


def test_answers_resolve_questions(cfg):
    s05 = next(c for c in SCENARIOS if c.id == "S05")
    d = run_pipeline(s05.note, s05.ticket, RuleBasedAdapter(), cfg)
    for q in d.rueckfragen:
        q.antwort = {"keine_arbeiten": "outlook profil neu angelegt, pst datei repariert",
                     "zeit": "vor ort 10:15-10:45"}.get(q.regel, "")
    d2 = run_pipeline(s05.note, s05.ticket, RuleBasedAdapter(), cfg, answers=d.rueckfragen)
    assert d2.bericht.arbeiten and not d2.rueckfragen


def test_secret_in_answer_is_redacted(cfg):
    s07 = next(c for c in SCENARIOS if c.id == "S07")
    d = run_pipeline(s07.note, s07.ticket, RuleBasedAdapter(), cfg)
    d.rueckfragen[0].antwort = "ja, neues Passwort ist Antw0rt!Leak#9"
    d2 = run_pipeline(s07.note, s07.ticket, RuleBasedAdapter(), cfg, answers=d.rueckfragen)
    assert "Antw0rt!Leak#9" not in d2.model_dump_json()
