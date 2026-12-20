"""Layer 2: a value that follows (or precedes) a German/English secret keyword.

Handles
- "Passwort: X", "PW = X", "Kennwort ist X", "pw lautet X", "neues PW X"
- compounds: "Admin-Passwort", "Gäste-WLAN-PW", "WPA2-Schlüssel", "Router-Kennwort"
- up to three filler words before an explicit separator: "pw steht hier: X"
- the value on the next line, or broken across two lines
- quoted values with spaces: Passwort: "mein geheimes Wort 7"
- user/password pairs: "Zugangsdaten: admin / X", "Router-Login: admin/admin" (vendor defaults, see defaults.py)
- reversed order: "X ist das neue Passwort"
- secrets described in words: "Kennwort ist der Firmenname rückwärts plus 1987"

and avoids false positives such as "Passwort zurückgesetzt", "Passwort ist im
Passwortmanager hinterlegt", "PIN-Belegung", "Pin 3 des Steckers".
"""
from __future__ import annotations

import re

from .defaults import is_default_password
from .entropy import is_allowlisted

_W = r"A-Za-zÄÖÜäöüß"

# Long, specific keywords: may be glued to a compound prefix ("Routerkennwort", "Adminpasswort").
_KW_LONG = r"""(?:
    pass(?:wort|wörter|woerter|word|phrase) | passwd
  | kennw(?:ort|örter|oerter)
  | zugangs(?:daten|code|info(?:rmation)?(?:en)?) | anmelde(?:daten|kennung|info(?:rmation)?(?:en)?)
  | login-?daten | credentials?
  | (?:t[üu]r|alarm|entsperr|sicherheits|tresor)code | pin-?code
  | api[-_ ]?(?:key|schl[üu]ssel|token|secret) | apikey
  | access[-_ ]?(?:key|token) | secret[-_ ]?key | client[-_ ]?secret | auth[-_ ]?token | bearer[-_ ]?token
  | pre-?shared[-_ ]?key | wpa2?[-_ ]?(?:key|psk|schl[üu]ssel) | wlan[-_ ]?(?:key|schl[üu]ssel)
  | netzwerkschl[üu]ssel | sicherheitsschl[üu]ssel | wifi[-_ ]?key
  | recovery[-_ ]?(?:key|code|schl[üu]ssel) | wiederherstellungs(?:schl[üu]ssel|code|kennwort)
  | backup[-_ ]?codes? | (?:2fa|mfa|otp)[-_ ]?(?:code|secret|seed)
  | (?:lizenz|produkt|product|license)[-_ ]?(?:schl[üu]ssel|key)
  | schl[üu]ssel
)"""
# Short keywords: must stand alone or after a hyphen/space ("Router-PW", "wlan pw"), never glued.
_KW_SHORT = r"(?:kennw\.|pwd|pw|pin|puk|psk|token|secret|key|pass)"

KEYWORD_RE = re.compile(
    rf"(?P<kw>{_KW_LONG}|(?<![{_W}0-9]){_KW_SHORT})(?:e?s(?=[ \t]*[:=]))?\d{{0,2}}(?![{_W}]|-[{_W}])",
    re.IGNORECASE | re.VERBOSE,
)
_CONTEXT_PREFIX = re.compile(rf"((?:[{_W}0-9]{{1,20}}[-_ ]?){{1,3}})$")

# keywords that are too generic to accept a value without it looking like a secret
_WEAK = re.compile(r"^(?:schl[üu]ssel|key|pass|token|secret)$", re.IGNORECASE)
_STRONG_QUALIFIER = re.compile(r"(?i)wlan|wpa|wifi|api|recovery|wiederherstell|lizenz|produkt|netzwerk|"
                               r"sicherheits|access|client|bitlocker|psk|admin|root|zugang|ssh|private|router")


def _context(text: str, start: int) -> str:
    """Up to three words glued/hyphenated directly before the keyword, same line."""
    line_start = text.rfind("\n", 0, start) + 1
    window = text[max(line_start, start - 40) : start]
    m = _CONTEXT_PREFIX.search(window)
    return m.group(1) if m else ""


_SEP = re.compile(rf"^(?:[ \t]+[{_W}0-9.\-/()]+){{0,3}}?[ \t]*(?::|=|->|=>|→)[ \t]*(?:\n[ \t]*){{0,2}}")
# "Passwort - X": a spaced dash. Weaker than a colon ("Passwort - Kunde ruft zurück"),
# so the value must also look like a secret.
_DASH_SEP = re.compile(rf"^(?:[ \t]+[{_W}0-9.()]+){{0,3}}?[ \t]+[-–—][ \t]+")
# "Router-Login: admin/admin123", "Zugang: admin / Tr0ub4dor&3": login words that only count
# with a user/password pair, because "Login" and "Zugang" alone are everyday words.
_LOGIN_PAIR = re.compile(
    rf"(?<![{_W}0-9])(?:[{_W}0-9]{{1,20}}-)?(?:zugang|zug[äa]nge|login|logins|anmeldung|benutzerkonto|account)"
    # up to three filler words, but only before an explicit separator: "Admin-Login dafür: u / p",
    # "Login für Fr. Yilmaz: u / p"
    rf"(?![{_W}])(?:(?:[ \t]+[{_W}0-9.()]+){{1,3}}?[ \t]*(?:[:=]|->|→)|[ \t]*(?:[:=]|->|→)?)[ \t]*"
    # "user / password" or "user:password" (the colon form without spaces, so "Login 09:00" stays prose)
    r"(?P<u>[\w.@\\-]{2,64})(?:[ \t]*/[ \t]*|:)(?P<v>[^\s/]{3,128})",
    re.IGNORECASE,
)
_WORD_CONN = re.compile(
    r"^[ \t]*(?:\((?:neu|alt|new|old)\)[ \t]*)?"
    r"(?P<conn>ist[ \t]+jetzt|ist[ \t]+nun|ist|lautet|lautete|lauten|war|wäre|sind|is|was|"
    r"(?:gesetzt|ge[äa]ndert|umgestellt|zur[üu]ckgesetzt)[ \t]+(?:auf|in|zu)|auf)\b[ \t:]*(?:\n[ \t]*){0,2}",
    re.IGNORECASE,
)
_FILLER_WORD_CONN = re.compile(
    rf"^(?:[ \t]+[{_W}0-9.\-/()]+){{1,4}}?[ \t]+(?P<conn>ist|lautet|lautete|lauten|war|is|was)\b[ \t:]*(?:\n[ \t]*){{0,2}}",
    re.IGNORECASE,
)
_CONNECTORS = {"ist", "lautet", "lautete", "lauten", "war", "is", "was"}
_BARE = re.compile(r"^(?:[ \t]*\n(?:[ \t]*\n)?[ \t]*|[ \t]+)")   # value on the next line, one blank line allowed
_QUOTED = re.compile(r"^([\"'„“‚‘»«`])(.{1,80}?)([\"'“”‘’«»`])")
_TOKEN = re.compile(r"^\S+")
_PAIR = re.compile(r"^[ \t]*/[ \t]*(\S+)")

STOPWORDS = {
    # articles, pronouns, prepositions, conjunctions
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "kein", "keine",
    "im", "in", "ins", "am", "an", "auf", "aus", "bei", "beim", "für", "fuer", "mit", "nach", "von", "vom",
    "zu", "zum", "zur", "über", "ueber", "unter", "per", "via", "laut", "lt", "gem", "gemäß", "und", "oder",
    "sowie", "aber", "da", "dass", "weil", "wie", "als", "wenn", "ob", "nicht", "nur", "noch", "schon",
    "bereits", "auch", "jetzt", "nun", "neu", "neue", "neues", "neuer", "alt", "alte", "altes", "alter",
    "sie", "er", "es", "ihr", "ihm", "ihn", "ihre", "ihren", "sein", "seine", "seinen", "man", "wir", "ich",
    "mein", "meine", "unser", "unsere", "dieses", "diese", "dieser", "jeder", "alle", "allen", "beide",
    "ja", "nein", "ok", "okay", "passt", "siehe", "s", "vgl", "bzw", "ca", "evtl", "ggf", "u", "a",
    # verbs and participles typical for notes
    "ist", "sind", "war", "wird", "wurde", "wurden", "werden", "muss", "müssen", "muessen", "soll", "sollte",
    "kann", "hat", "haben", "hatte", "läuft", "laeuft", "geht", "funktioniert",
    "geändert", "geaendert", "ändern", "aendern", "zurückgesetzt", "zurueckgesetzt", "zurücksetzen",
    "abgelaufen", "vergessen", "gesperrt", "entsperrt", "gesetzt", "hinterlegt", "erneuert", "aktualisiert",
    "rotiert", "eingegeben", "eingetragen", "notiert", "dokumentiert", "gespeichert", "abgelegt", "vergeben",
    "eingerichtet", "angelegt", "verschickt", "mitgeteilt", "übergeben", "uebergeben", "erstellt", "generiert",
    "getestet", "geprüft", "geprueft", "falsch", "korrekt", "richtig", "bekannt", "unbekannt", "vorhanden",
    "unverändert", "unveraendert", "leer", "erforderlich", "benötigt", "notwendig", "manuell", "automatisch",
    "temporär", "temporaer", "sicher", "initial", "änderung", "aenderung", "reset", "eingeben",
    "generieren", "rotieren", "widerrufen", "erzeugen", "hinterlegen", "speichern", "dokumentieren", "prüfen",
    "pruefen", "löschen", "loeschen", "eintragen", "vergeben", "erneuern", "anpassen", "setzen", "mitteilen",
    # places where a password is stored, not the password itself
    "passwortmanager", "kennwortmanager", "keeper", "bitwarden", "vaultwarden", "vault", "keepass",
    "1password", "tresor", "safe", "doku", "dokumentation", "wiki", "itglue", "hudu", "kundenakte",
    # channels / time words
    "telefonisch", "mündlich", "muendlich", "sms", "mail", "e-mail", "email", "brief", "zettel",
    "heute", "morgen", "gestern", "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag",
    "sonntag", "beim", "nächsten", "naechsten", "nächste", "login", "anmeldung", "policy", "richtlinie",
    "manager", "verwaltung", "abfrage", "eingabe", "feld", "länge", "laenge", "komplexität", "schutz",
    # english
    "the", "is", "was", "has", "been", "changed", "expired", "set", "for", "to", "of", "reset", "stored",
}

_DESCRIPTION_CUES = re.compile(
    r"(?i)\b(?:plus|rückwärts|rueckwaerts|gefolgt von|danach|anschließend|anschliessend|davor|dahinter|"
    r"großbuchstaben?|grossbuchstaben?|kleinbuchstaben?|sonderzeichen|geburtsdatum|geburtstag|jahreszahl|"
    r"firmenname[n]?|vorname[n]?|nachname[n]?|name des|namen des|kennzeichen|hundename|katzenname|"
    r"telefonnummer|postleitzahl|plz|wie immer|wie üblich|wie ueblich|das übliche|das uebliche|"
    r"das gleiche wie|dasselbe wie|selbe wie|wie beim|anfangsbuchstaben|ohne leerzeichen|ausrufezeichen|"
    r"und dann|mit der zahl|mit den zahlen|hausnummer)\b|\+\s*\d"
)

_REVERSED = re.compile(
    r"(?<!\S)(?P<v>\S{4,64})[ \t]+(?:ist|war|wäre|als|is)[ \t]+(?:das|der|die|unser|ihr|sein|the)?[ \t]*"
    r"(?:neue[snr]?|aktuelle[snr]?|alte[snr]?|new)?[ \t]*(?:[A-Za-zÄÖÜäöüß0-9]+-)*"
    r"(?:passwort|kennwort|pw|pin|password|wlan-schl[üu]ssel|schl[üu]ssel|key|token|zugangscode|code)\b",
    re.IGNORECASE,
)

_EDGE_PUNCT = "\"'„“”‚‘’»«`()[]{}<>.,;:!?"


def _core(v: str) -> str:
    return v.strip(_EDGE_PUNCT)


def looks_secret(v: str) -> bool:
    """A value that does not look like normal language."""
    c = _core(v)
    if len(c) < 6 or is_allowlisted(c):
        return False
    lower = any(ch.islower() for ch in c)
    upper = any(ch.isupper() for ch in c)
    digit = any(ch.isdigit() for ch in c)
    special = any(not ch.isalnum() for ch in c)
    letters = lower or upper
    if digit and letters:
        return True
    if special and letters and any(ch in "!#$%&*+=?@^~§€|" for ch in c):
        return True
    if c.isdigit() and len(c) >= 6:
        return True
    # mixed case inside the word (not just a capitalised noun), e.g. "kXmPqR"
    if lower and upper and sum(1 for ch in c[1:] if ch.isupper()) >= 2:
        return True
    return False


def _is_placeholder(v: str) -> bool:
    return "[GEHEIMNIS:" in v or "[PERSON_" in v


def classify(keyword: str) -> str:
    k = keyword.lower()
    if re.search(r"wlan|wpa|psk|wifi|netzwerkschl|pre-?shared|sicherheitsschl", k):
        return "WLAN_KEY"
    if re.search(r"recovery|wiederherstell|backup|2fa|mfa|otp", k):
        return "RECOVERY_KEY"
    if re.search(r"lizenz|produkt|product|license", k):
        return "LIZENZSCHLUESSEL"
    if re.search(r"\bpin|^pin|puk|code", k):
        return "PIN"
    if re.search(r"api|access|secret|token|bearer|key|schl", k):
        return "API_KEY"
    if re.search(r"zugang|anmelde|login|credential", k):
        return "ZUGANGSDATEN"
    return "PASSWORT"


def _sentence_end(text: str, start: int) -> int:
    m = re.compile(r"[.!?](?=\s|$)|\n").search(text, start)
    end = m.start() if m else len(text)
    return min(end, start + 160)


def find_keyword_spans(text: str) -> list[tuple[int, int, str, str]]:
    """Return (start, end, typ, rule) spans for layer 2."""
    out: list[tuple[int, int, str, str]] = []
    for km in KEYWORD_RE.finditer(text):
        core = km.group("kw")
        kw = _context(text, km.start()) + core
        typ = classify(kw)
        weak = bool(_WEAK.match(core.strip())) and not _STRONG_QUALIFIER.search(kw)
        pos = km.end()
        rest = text[pos : pos + 400]

        explicit = False
        m = _SEP.match(rest)
        if m:
            fill = [w for w in re.split(r"[ \t]+", rest[: m.end()].strip(" \t:=->→\n")) if w]
            if any(looks_secret(w) for w in fill) or any(w.lower() in _CONNECTORS for w in fill[:-1]):
                # "Kennwort lautet ab3D:Xy9q": the "filler" before ":"/"=" is the start of the value;
                # the connector rules below take the whole token after "lautet"/"ist"
                m = None
        if m:
            explicit = True
        elif _DASH_SEP.match(rest):
            m = _DASH_SEP.match(rest)            # not explicit: value must look like a secret
        else:
            m = _WORD_CONN.match(rest)
            if m:
                # "Passwort ist X" is explicit; "Passwort auf Wunsch geändert" is not
                explicit = m.group("conn").lower() != "auf"
            else:
                m = _FILLER_WORD_CONN.match(rest)
                if m:
                    explicit = True
                else:
                    m = _BARE.match(rest)
        if not m:
            continue
        vstart = pos + m.end()
        after = text[vstart : vstart + 200]

        q = _QUOTED.match(after)
        if q:
            s, e = vstart + q.start(2), vstart + q.end(2)
            value = q.group(2)
        else:
            t = _TOKEN.match(after)
            if not t:
                continue
            s, e = vstart, vstart + t.end()
            value = t.group(0)

        core = _core(value).lower()
        if _is_placeholder(value):
            continue

        # "Zugangsdaten: sa / X", "Zugangsdaten: login / 8429": judge a user/password pair as a
        # whole, before the user part ("sa", "login") is dropped as too short or as a filler word
        pair = _PAIR.match(text[e : e + 120]) if not q else None
        if pair and not _is_placeholder(pair.group(1)):
            pw = pair.group(1)
            if explicit or looks_secret(pw) or is_default_password(pw, user=value):
                out.append((s, e + pair.end(), typ, "keyword"))
                continue

        # a password described in words: redact the rest of the sentence
        if (core in STOPWORDS or not looks_secret(value)) and explicit and not weak:
            sent_end = _sentence_end(text, vstart)
            if _DESCRIPTION_CUES.search(text[vstart:sent_end]):
                out.append((vstart, sent_end, "UMSCHRIEBEN", "described"))
                continue

        if core in STOPWORDS or not core:
            continue
        if typ == "PIN":
            digits = sum(ch.isdigit() for ch in value)
            if digits < 4 and not looks_secret(value):
                continue
        elif weak or not explicit:
            if not looks_secret(value) and not is_default_password(value):
                continue
        else:
            if len(core) < 3:
                continue
            # an explicit separator followed by a plain German word in lower case that is
            # clearly prose ("Passwort: siehe Ticket") is filtered by STOPWORDS above; anything
            # else after "Passwort:" is treated as the secret (fail closed).

        # user/password pair: "admin / Geheim123"
        pair = _PAIR.match(text[e : e + 120])
        if pair:
            e = e + pair.end()

        # value broken across a line: "pw: Pete\nrsen!Gast#77"
        if e < len(text) and text[e:e + 40].lstrip(" \t").startswith("\n"):
            nxt = re.match(r"[ \t]*\n(?:[ \t]*\n)?[ \t]*(\S{2,32})[ \t]*(?=\n|$)", text[e : e + 80])
            if nxt and (looks_secret(nxt.group(1)) or len(_core(value)) <= 6):
                if _core(nxt.group(1)).lower() not in STOPWORDS:
                    e = e + nxt.end(1)
        out.append((s, e, typ, "keyword"))

    for lm in _LOGIN_PAIR.finditer(text):
        # the whole token, like the keyword rule: "admin/Sommer2026!" must not leave the "!" behind
        v = lm.group("v")
        if _is_placeholder(v) or not (looks_secret(v) or is_default_password(v, user=lm.group("u"))):
            continue
        s = lm.start("v")
        out.append((s, s + len(v), "ZUGANGSDATEN", "keyword"))

    for rm in _REVERSED.finditer(text):
        v = rm.group("v")
        if _is_placeholder(v) or not looks_secret(v):
            continue
        s, e = rm.span("v")
        out.append((s, e, classify(rm.group(0).split()[-1]), "reversed"))
    return out
