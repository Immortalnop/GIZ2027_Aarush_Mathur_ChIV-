"""Follow-up questions: ask instead of guess. At most three, in priority order.

Each rule fires only when its fact is missing. Zero questions is a valid result.
"""
from __future__ import annotations

import re

from .models import Bericht, Finding, Rueckfrage, Ticket

_SOLVED = re.compile(r"(?i)\b(?:behoben|gelöst|geloest|erledigt|läuft(?:\s+wieder)?|laeuft|funktioniert(?:\s+wieder)?|"
                     r"geht\s+wieder|ok\b|okay|in\s+ordnung|wieder\s+normal|nicht\s+(?:gelöst|behoben)|"
                     r"weiterhin|besteht\s+(?:weiter|noch)|offen|teilweise|workaround|provisorisch)")
_PROBLEM = re.compile(r"(?i)\b(?:störung|stoerung|fehler|defekt|geht\s+nicht|funktioniert\s+nicht|ausfall|"
                      r"fällt\s+aus|druckt\s+nicht|kein(?:e|en)?\s+(?:netz|verbindung|zugriff|daten)|problem|"
                      r"langsam|startet\s+nicht|nicht\s+mehr|schlägt\s+fehl|fehlgeschlagen|abbruch|incident|"
                      r"ausgesperrt|gesperrt|keine\s+lesbaren)")
_TIME = re.compile(r"(?i)(?<![\d.:])\d{1,2}:\d{2}(?![\d:])|(?<![\d.:])\d{1,2}\.\d{2}\s*(?:-|–|bis)\s*\d{1,2}\.\d{2}(?![\d.])|"
                   r"\b\d{1,2}(?:[.:]\d{2})?\s*uhr\b|\b\d+(?:[.,]\d+)?\s*(?:h|std\.?|stunden?|min\.?|minuten)\b|"
                   r"\bganztägig|\bhalbtags|"
                   r"\bvon\s+\d{1,2}(?:[.:]\d{2})?\s*(?:uhr\s+)?bis\s+\d{1,2}(?:[.:]\d{2})?\b")
_HW_SWAP = re.compile(r"(?i)\b(?:getauscht|ausgetauscht|ersetzt|eingebaut|gewechselt|in\s+betrieb\s+genommen)\b")
_HW_WORD = re.compile(r"(?i)\b(?:gerät|laptop|notebook|pc|rechner|switch|drucker|router|server|festplatte|platte|ssd|"
                      r"hdd|firewall|access\s*point|monitor|netzteil|mainboard|akku|usv|nas|telefon|handy|tablet|"
                      r"scanner|dockingstation|docking)\w*")
_SERIAL = re.compile(r"(?i)\b(?:sn|s/n|seriennr\.?|seriennummer|serial|service\s*tag|asset)\b")
_VAGUE = re.compile(r"(?i)\b(?:nochmal|noch\s+mal|später|spaeter|irgendwann|mal\s+schauen|schauen|checken|"
                    r"beobachten|nächstes\s+mal|naechstes\s+mal|bei\s+gelegenheit|zeitnah|demnächst)\b")
_DATE = re.compile(r"(?i)\b(?:bis|am|ab)\s+\d|\b\d{1,2}\.\d{1,2}\.|\bkw\s*\d|\bkalenderwoche|\bmorgen\b|"
                   r"\bheute\b|\bübermorgen|\bmontag|\bdienstag|\bmittwoch|\bdonnerstag|\bfreitag|\bnächste\s+woche|"
                   r"\bnaechste\s+woche|\bende\s+(?:der\s+)?woche|\bheute\s+nacht")

QUESTIONS = {
    "geheimnis": (1, "Im Text standen Zugangsdaten im Klartext (entfernt). Wurden sie im Passwortmanager hinterlegt "
                     "und – falls nötig – geändert?"),
    "keine_arbeiten": (2, "Welche Tätigkeiten haben Sie vor Ort konkret durchgeführt?"),
    "geloest": (3, "Ist das ursprüngliche Problem vollständig behoben?"),
    "zeit": (4, "Von wann bis wann waren Sie vor Ort (Arbeitszeit)?"),
    "seriennummer": (5, "Welche Seriennummer hat das neu eingesetzte Gerät?"),
    "vage_folgeaufgabe": (6, "Was genau soll bei der Folgeaufgabe erledigt werden und bis wann?"),
}


def generate(note: str, ticket: Ticket, bericht: Bericht, findings: list[Finding], max_questions: int = 3,
             ticket_text: str = "") -> list[Rueckfrage]:
    text = f"{note}\n{ticket_text}"
    fired: list[str] = []
    if any(f.typ != "SCAN_FEHLER" for f in findings):
        fired.append("geheimnis")
    if not bericht.arbeiten:
        fired.append("keine_arbeiten")
    problem_ticket = bool(_PROBLEM.search(f"{ticket.kategorie or ''} {ticket.beschreibung}"))
    if problem_ticket and not _SOLVED.search(note):
        fired.append("geloest")
    if not _TIME.search(text):
        fired.append("zeit")
    if any(_HW_SWAP.search(ln) and _HW_WORD.search(ln) for ln in note.splitlines()) and not _SERIAL.search(text):
        fired.append("seriennummer")
    if any(_VAGUE.search(f"{e.text} {e.quelle}") and not _DATE.search(f"{e.text} {e.quelle}") for e in bericht.folgeaufgaben):
        fired.append("vage_folgeaufgabe")
    fired.sort(key=lambda r: QUESTIONS[r][0])
    return [Rueckfrage(regel=r, prioritaet=QUESTIONS[r][0], frage=QUESTIONS[r][1]) for r in fired[:max(0, max_questions)]]
