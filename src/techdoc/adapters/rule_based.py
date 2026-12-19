"""Deterministic rule-based extractor: no model, used for CI, tests and as fallback.

It splits the note into clauses and classifies them with German verb and
keyword cues. Every entry's ``quelle`` is a verbatim slice of the note, so the
output is grounded by construction.
"""
from __future__ import annotations

import re
from typing import Any

from ..glossary import expand
from .base import BaseAdapter

_ABBREV = {"fa", "inst", "deinst", "neuinst", "ca", "bzw", "hr", "fr", "dr", "nr", "ggf", "evtl", "usw", "max",
           "min", "sek", "std", "tel", "akt", "konf", "inkl", "zzgl", "bzgl", "z.b", "d.h", "u.a", "mo", "di",
           "mi", "do", "sa", "so", "og", "eg", "ug", "kd", "str", "abt", "geb", "stk", "vers", "v"}

FOLLOW = re.compile(
    r"(?i)\b(?:noch\s+nicht|noch\s+offen|offen\b|todo|to\s*do|muss|müssen|muessen|sollte|soll\b|bestellen|"
    r"bestellt\s+werden|angebot|anbieten|nachliefern|nachreichen|klären|klaeren|rücksprache|ruecksprache|"
    r"rückruf|rueckruf|zurückrufen|termin\b|nächste[snm]?\s+(?:mal|woche|termin)|naechste[snm]?\s+(?:mal|woche)|"
    r"später|spaeter|beobachten|wiedervorlage|nochmal|noch\s+mal|prüfen\s+ob|pruefen\s+ob|kontrollieren\s+ob|"
    r"ausstehend|folgt\b|fehlt\s+noch|ersatzteil|umstellen|kunde\s+(?:will|wünscht|möchte|moechte)|"
    r"erinnern|nachfassen|einplanen)"
)
ACTION = re.compile(
    r"(?i)(?:\b(?:inst\.|deinst\.|neuinst\.|neustart|reboot|ok|erledigt\s+(?:und|durch))|"
    r"\b\w*(?:getauscht|ersetzt|installiert|eingerichtet|gestartet|gelöscht|geloescht|geleert|eingespielt|"
    r"angelegt|zugewiesen|entsperrt|zurückgesetzt|zurueckgesetzt|abgerufen|geholt|erstellt|abgelegt|verbunden|"
    r"getestet|geprüft|geprueft|erfasst|vergeben|ergänzt|ergaenzt|mitgenommen|abgeschlossen|angehalten|"
    r"entfernt|deaktiviert|aktiviert|eingetragen|erneuert|nachgeladen|gemacht|durchgeführt|durchgefuehrt|"
    r"informiert|aktualisiert|konfiguriert|umgestellt|geändert|geaendert|angeschlossen|verkabelt|gereinigt|"
    r"gepatcht|gesichert|wiederhergestellt|eingebaut|ausgebaut|montiert|eingewiesen|geschult|übergeben|"
    r"uebergeben|ausgelesen|analysiert|gemessen|freigeschaltet|migriert|kopiert|verschoben|eingestellt|"
    r"hinzugefügt|hinzugefuegt|registriert|lizenziert|aufgesetzt|ausgerollt|verteilt|bereinigt|repariert|"
    r"gewechselt|getauscht)\b)"
)
CHANGE = re.compile(
    r"(?i)(?:\b(?:inst\.|neuinst\.)|getauscht|ausgetauscht|ersetzt|eingebaut|installiert|aktualisiert|"
    r"\bupdate\b|upgrade|angelegt|zugewiesen|konfiguriert|umgestellt|geändert|geaendert|deaktiviert|"
    r"\baktiviert|gelöscht|geloescht|geleert|eingetragen|erneuert|zurückgesetzt|zurueckgesetzt|vergeben|"
    r"\btrunk\b|freigeschaltet|migriert|eingestellt|hinzugefügt|registriert|gewechselt|eingespielt)"
)
NOT_ACTION_ONLY = re.compile(r"(?i)^\s*(?:vor\s+ort|arbeitszeit|dauer|zeit|anfahrt|fahrzeit)\b|^\s*\d{1,2}[:.]\d{2}(?!\d)")
CAUSE = re.compile(r"(?i)^\s*(?:ursache|fehler|grund)\s*:\s*")
RESULT_ONLY = re.compile(r"(?i)^\s*(?:erledigt|fertig|läuft(?:\s+wieder)?|laeuft|ok|behoben|gelöst|geloest|"
                         r"funktioniert(?:\s+wieder)?|kunde\s+zufrieden|kunde\s+informiert|passt)\s*[.!]?\s*$")


def _paren_depths(line: str) -> list[int]:
    depth, out = 0, []
    for ch in line:
        if ch in "([":
            depth += 1
        out.append(depth)
        if ch in ")]" and depth > 0:
            depth -= 1
    return out + [0]


def _outside_parens(seg: str) -> str:
    return re.sub(r"\([^)]*\)?", " ", seg)


def _split_spans(line: str) -> list[tuple[int, int]]:
    """Split a line into clause spans at ';', ', ' and sentence ends (not after abbreviations)."""
    cuts = [0]
    depth_at = _paren_depths(line)
    for m in re.finditer(r";\s*|,\s+|[.!?]\s+", line):
        sep = m.group(0)
        if depth_at[m.start()] > 0:
            continue
        if sep[0] in ".!?" and sep[0] == ".":
            before = re.search(r"([\w.]+)\.$", line[: m.start() + 1])
            word = (before.group(1) if before else "").lower().rstrip(".")
            if word in _ABBREV or (word and word[-1].isdigit()) or len(word) <= 1:
                continue
        cuts.append(m.end())
    cuts.append(len(line))
    spans = []
    for a, b in zip(cuts, cuts[1:]):
        seg = line[a:b]
        s = a + (len(seg) - len(seg.lstrip()))
        e = a + len(seg.rstrip().rstrip(",;"))
        if e > s:
            spans.append((s, e))
    return spans


def _merge_fragments(line: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Attach verb-less fragments ("SN 123", "win11 + updates") to the clause before them."""
    out: list[list[int]] = []
    for s, e in spans:
        seg = line[s:e]
        is_clause = ACTION.search(seg) or FOLLOW.search(seg) or CAUSE.match(seg) or RESULT_ONLY.match(seg)
        if out and not is_clause:
            out[-1][1] = e
        else:
            out.append([s, e])
    return [(a, b) for a, b in out]


def _display(seg: str) -> str:
    t = expand(seg.strip().rstrip(".,;"))
    t = re.sub(r"\s+\+\s+", " und ", t)
    t = re.sub(r"\s*->\s*", " → ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:1].upper() + t[1:] if t else t


class RuleBasedAdapter(BaseAdapter):
    name = "rule_based"
    is_rule_based = True

    def describe(self) -> str:
        return "regelbasiert"

    def extract(self, note: str, ticket: dict[str, Any] | None = None) -> dict[str, list[dict[str, str]]]:
        self.last_prompt = note
        result: dict[str, list[dict[str, str]]] = {"arbeiten": [], "aenderungen": [], "folgeaufgaben": []}
        seen: set[tuple[str, str]] = set()

        def add(section: str, seg: str, text: str | None = None) -> None:
            txt = text or _display(seg)
            key = (section, txt.lower())
            if txt and key not in seen:
                seen.add(key)
                result[section].append({"text": txt, "quelle": seg.strip()})

        for line in (note or "").splitlines():
            if not line.strip():
                continue
            spans = _merge_fragments(line, _split_spans(line))
            for s, e in spans:
                seg = line[s:e]
                if NOT_ACTION_ONLY.search(seg) or RESULT_ONLY.match(seg):
                    continue
                # "toner leer -> toner bestellen": split only when the right side is a follow-up
                if "->" in seg:
                    left, right = seg.split("->", 1)
                    if FOLLOW.search(right) and not ACTION.search(left):
                        if FOLLOW.search(right):
                            add("folgeaufgaben", right.strip())
                        continue
                if CAUSE.match(seg):
                    add("arbeiten", seg, "Ursache ermittelt: " + _display(CAUSE.sub("", seg)))
                    continue
                if FOLLOW.search(_outside_parens(seg)) and not re.search(r"(?i)\bnicht\s+(?:gelöst|geloest|behoben)\b", seg):
                    add("folgeaufgaben", seg)
                    continue
                if ACTION.search(seg):
                    add("arbeiten", seg)
                    without_checks = re.sub(r"(?i)\bneu\s*gestartet|neustart|getestet|geprüft|geprueft", "", seg)
                    if CHANGE.search(without_checks):
                        add("aenderungen", seg)
        return result

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        note = user.split("<notiz>", 1)[-1].split("</notiz>", 1)[0] if "<notiz>" in user else user
        return self.extract(note)
