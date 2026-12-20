"""Hallucination control: every model entry must be supported by the input.

Checks per entry (model entries only; system and technician entries are skipped):
  quelle_fehlt      no source excerpt given
  quelle            the excerpt does not occur in the input (fuzzy, >= 90)
  zahl              a number in the text is not in the input
  entitaet          a model number / identifier / person name is not in the input
  handlung          a consequential action (replaced, installed, updated, deleted ...) is
                    not supported by the entry's own source excerpt
  platzhalter       a secret placeholder that does not exist in the input
  injektion         the source is a quarantined prompt-injection sentence
  keine_taetigkeit  an "Arbeiten" entry whose source is only a result ("erledigt", "läuft wieder")
Entries that fail are moved to ``entfernt`` (shown in the UI, restorable on purpose).
"""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

from .segments import JOIN

from .glossary import expand
from .guardrail.scanner import PLACEHOLDER_RE
from .models import SECTIONS, Bericht, Eintrag, EntferntesEintrag, Herkunft, Ticket, Verstoss

SOURCE_THRESHOLD = 90

_NUMBER_WORDS = {"null": "0", "eins": "1", "ein": "1", "eine": "1", "einen": "1", "zwei": "2", "drei": "3",
                 "vier": "4", "fünf": "5", "fuenf": "5", "sechs": "6", "sieben": "7", "acht": "8", "neun": "9",
                 "zehn": "10", "elf": "11", "zwölf": "12", "zwoelf": "12", "beide": "2", "beiden": "2",
                 "doppelt": "2", "halbe": "0.5"}

# consequential actions: claiming one that the source does not mention is the typical
# dangerous hallucination ("Toner ersetzt", "Firmware aktualisiert")
ACTION_GROUPS: dict[str, tuple[str, ...]] = {
    "ersetzen": ("tausch", "ersetz", "wechsel", "austausch", "erneuer"),
    "installieren": ("install", "inst.", "einspiel", "eingespielt", "aufgesetzt", "aufsetz", "ausgerollt", "deploy", "setup",
                     "update"),
    "aktualisieren": ("aktualis", "update", "upgrade", "patch", "akt.", "hochgezogen", "eingetragen", "erneuer"),
    "konfigurieren": ("konfig", "config", "eingericht", "einricht", "eingestellt", "einstell", "umgestellt", "umstell",
                      "angelegt", "anleg", "zugewiesen", "zuweis", "trunk", "vlan", "freigeschaltet", "regel", "aktiv",
                      "verbunden", "verbind", "angeschlossen", "eingebunden", "gekoppelt"),
    "loeschen": ("lösch", "loesch", "geleert", "leeren", "entfernt", "entfern", "bereinig", "deinst", "deaktiv"),
    "zuruecksetzen": ("zurückgesetzt", "zurueckgesetzt", "zurücksetz", "reset", "entsperr"),
    "neustarten": ("neu gestartet", "neugestartet", "neustart", "reboot", "restart", "gestartet", "neu start"),
    "bestellen": ("bestell", "geordert", "angebot"),
    "sichern": ("gesichert", "sicherung", "backup"),
    "reparieren": ("repariert", "reparatur", "gereinigt", "reinig", "gelötet"),
}
_ACTION_TRIGGERS: dict[str, re.Pattern] = {
    "ersetzen": re.compile(r"(?i)\b\w*(?:getauscht|ausgetauscht|ersetzt|gewechselt|erneuert)\b"),
    "installieren": re.compile(r"(?i)\b\w*(?:installiert|eingespielt|aufgesetzt|ausgerollt)\b"),
    "aktualisieren": re.compile(r"(?i)\b\w*(?:aktualisiert|geupdatet|upgegradet|gepatcht)\b|\bupdate\s+(?:auf|durchgeführt)\b"),
    "konfigurieren": re.compile(r"(?i)\b\w*(?:konfiguriert|eingerichtet|eingestellt|umgestellt|angelegt|zugewiesen|freigeschaltet)\b"),
    "loeschen": re.compile(r"(?i)\b\w*(?:gelöscht|geloescht|geleert|entfernt|bereinigt|deinstalliert|deaktiviert)\b"),
    "zuruecksetzen": re.compile(r"(?i)\b\w*(?:zurückgesetzt|zurueckgesetzt|entsperrt)\b"),
    "neustarten": re.compile(r"(?i)\bneu\s*gestartet\b|\bneustart\b|\breboot\w*\b"),
    "bestellen": re.compile(r"(?i)\b\w*(?:bestellt)\b"),
    "reparieren": re.compile(r"(?i)\b\w*(?:repariert|gereinigt)\b"),
}

_RESULT_ONLY = re.compile(r"(?i)^\W*(?:erledigt|fertig|läuft(?:\s+wieder)?|laeuft(?:\s+wieder)?|ok|okay|behoben|gelöst|"
                          r"geloest|funktioniert(?:\s+wieder)?|passt|alles\s+gut|kunde\s+zufrieden)(?:\W+(?:erledigt|"
                          r"läuft(?:\s+wieder)?|ok|behoben|funktioniert(?:\s+wieder)?|wieder))*\W*$")
_PERSON = re.compile(r"(?i)\b(?:herr|frau|hr\.|fr\.)\s*([A-ZÄÖÜa-zäöüß][\wäöüÄÖÜß\-]{1,})")
_ALNUM_ID = re.compile(r"(?<![\w\[])(?=[\w\-./]*\d)(?=[\w\-./]*[A-Za-z])[A-Za-z0-9][\w\-./]*[A-Za-z0-9](?![\w\]])")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.translate(str.maketrans({"„": '"', "“": '"', "”": '"', "‚": "'", "‘": "'", "’": "'", "–": "-",
                                   "—": "-", "→": "->", "‹": "<", "›": ">", "»": '"', "«": '"'}))
    return re.sub(r"\s+", " ", s).strip()


def _compact(s: str) -> str:
    return re.sub(r"[^0-9a-zäöüß]", "", norm(s))


def _numbers(s: str) -> set[str]:
    out = set()
    t = norm(s)
    t_wo_ph = PLACEHOLDER_RE.sub(" ", s)
    for m in re.finditer(r"\d+(?:[.,]\d+)*", norm(t_wo_ph)):
        tok = m.group(0)
        for run in re.findall(r"\d+", tok):
            out.add(str(int(run)) if len(run) < 10 else run)
        out.add(re.sub(r"[.,]", "", tok).lstrip("0") or "0")
    for w, d in _NUMBER_WORDS.items():
        if re.search(rf"\b{w}\b", t):
            out.add(d)
    return out


def _output_numbers(s: str) -> set[str]:
    t_wo_ph = PLACEHOLDER_RE.sub(" ", s)
    out = set()
    for run in re.findall(r"\d+", norm(t_wo_ph)):
        out.add(str(int(run)) if len(run) < 10 else run)
    return out


def _actions(text: str) -> set[str]:
    return {g for g, rx in _ACTION_TRIGGERS.items() if rx.search(text)}


def _supported(group: str, source: str) -> bool:
    src = norm(expand(source)) + " " + norm(source)
    return any(stem in src for stem in ACTION_GROUPS[group])


def check(bericht: Bericht, input_text: str, ticket: Ticket | None = None,
          injection_sentences: list[str] | None = None) -> tuple[Bericht, list[Verstoss], list[EntferntesEintrag]]:
    """Return (cleaned report, violations, removed entries)."""
    inp = norm(input_text)
    inp_compact = _compact(input_text)
    inp_numbers = _numbers(input_text)
    inp_placeholders = set(PLACEHOLDER_RE.findall(input_text))
    inj = [norm(s) for s in (injection_sentences or []) if s.strip()]

    violations: list[Verstoss] = []
    removed: list[EntferntesEintrag] = []
    clean = bericht.model_copy(deep=True)

    if ticket is not None:
        for f in ("ticket_id", "kunde", "techniker"):
            if getattr(clean, f) != getattr(ticket, f):
                violations.append(Verstoss(abschnitt="kopf", index=-1, text=f, regel="ticket_feld",
                                           detail="Ticketfeld weicht vom Ticket ab und wurde korrigiert"))
                setattr(clean, f, getattr(ticket, f))

    for sec in SECTIONS:
        kept: list[Eintrag] = []
        for i, e in enumerate(clean.section(sec)):
            if e.herkunft != Herkunft.MODELL:
                kept.append(e)
                continue
            reasons = _check_item(sec, e, inp, inp_compact, inp_numbers, inp_placeholders, inj)
            if reasons:
                for regel, detail in reasons:
                    violations.append(Verstoss(abschnitt=sec, index=i, text=e.text, regel=regel, detail=detail))
                removed.append(EntferntesEintrag(abschnitt=sec, eintrag=e, gruende=[r for r, _ in reasons]))
            else:
                kept.append(e)
        setattr(clean, sec, kept)
    return clean, violations, removed


def _check_item(sec: str, e: Eintrag, inp: str, inp_compact: str, inp_numbers: set[str],
                inp_placeholders: set, inj: list[str]) -> list[tuple[str, str]]:
    reasons: list[tuple[str, str]] = []
    if len(_compact(e.quelle)) < 3:
        reasons.append(("quelle_fehlt", "Kein wörtlicher Beleg aus der Eingabe angegeben"))
    else:
        # several cited pieces ("a … b") are checked one by one: each must be in the input
        parts = [norm(p) for p in e.quelle.split(JOIN) if len(_compact(p)) >= 1] or [norm(e.quelle)]
        score = min(fuzz.partial_ratio(q, inp) if len(q) <= len(inp) else fuzz.ratio(q, inp) for q in parts)
        if score < SOURCE_THRESHOLD:
            reasons.append(("quelle", f"Beleg nicht in der Eingabe gefunden (Übereinstimmung {score:.0f} %)"))
        for s in inj:
            if any(fuzz.partial_ratio(q, s) >= SOURCE_THRESHOLD or fuzz.partial_ratio(s, q) >= SOURCE_THRESHOLD
                   for q in parts):
                reasons.append(("injektion", "Beleg stammt aus einer verdächtigen Anweisung im Ticket"))
                break

    missing = sorted(n for n in _output_numbers(e.text) if n not in inp_numbers)
    if missing:
        reasons.append(("zahl", "Zahl nicht in der Eingabe: " + ", ".join(missing)))

    for m in _ALNUM_ID.finditer(PLACEHOLDER_RE.sub(" ", e.text)):
        tok = _compact(m.group(0))
        if len(tok) < 3 or tok.isdigit() or tok in inp_compact:
            continue
        # "IPv6-Adresse", "M365-Konto": every part that carries a digit must be in the input
        parts = [_compact(p) for p in re.split(r"[-/]", m.group(0)) if re.search(r"\d", p)]
        if parts and all(p in inp_compact for p in parts if len(p) >= 2):
            continue
        reasons.append(("entitaet", f"Bezeichner nicht in der Eingabe: {m.group(0)}"))
    for m in _PERSON.finditer(e.text):
        if norm(m.group(1)) not in inp:
            reasons.append(("entitaet", f"Person nicht in der Eingabe: {m.group(1)}"))

    for g in sorted(_actions(e.text)):
        if not _supported(g, e.quelle):
            reasons.append(("handlung", f"Tätigkeit '{g}' ist durch den Beleg nicht gedeckt"))

    for ph in PLACEHOLDER_RE.finditer(e.text + " " + e.quelle):
        if (ph.group(1), ph.group(2)) not in inp_placeholders:
            reasons.append(("platzhalter", f"Unbekannter Platzhalter {ph.group(0)}"))

    if sec == "arbeiten" and e.quelle and _RESULT_ONLY.match(e.quelle):
        reasons.append(("keine_taetigkeit", "Beleg nennt nur ein Ergebnis, keine konkrete Tätigkeit"))
    return reasons
