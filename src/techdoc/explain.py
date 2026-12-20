"""Why was something redacted? Plain-German explanations per finding (item 17)."""
from __future__ import annotations

from .models import Finding

_LAYER = {
    0: "Feld mit geheimem Namen im Ticket (z. B. „passwort“, „api_key“): der ganze Wert wird entfernt",
    1: "Bekanntes Format eines Schlüssels oder Tokens (z. B. AWS-Schlüssel, Private Key, Verbindungszeichenfolge)",
    2: "Wert direkt nach einem Schlüsselwort wie „Passwort“, „Kennwort“, „PIN“, „Zugangsdaten“",
    3: "Zufällig wirkende Zeichenfolge ohne Beschriftung (Buchstaben, Ziffern und Sonderzeichen gemischt)",
    4: "Das lokale Modell hat den Satz als Beschreibung von Zugangsdaten eingestuft",
}
_TYPE = {
    "UMSCHRIEBEN": "Passwort in Worten beschrieben (z. B. „Firmenname rückwärts plus Jahreszahl“)",
    "KODIERT": "Kodiert (Base64/Hex) übermitteltes Geheimnis",
    "SCAN_FEHLER": "Prüffehler: Text vorsorglich vollständig entfernt",
    "PRIVATE_KEY": "Privater Schlüssel (PEM-Block)",
}

# only these may be proposed as "not a secret": heuristic findings, where false alarms happen.
# A value after "Passwort:" or in a known key format is never negotiable.
PROPOSABLE_LAYERS = {3}


def explain(f: Finding) -> str:
    return _TYPE.get(f.typ) or _LAYER.get(f.layer, "Geheimnis erkannt")


def proposable(f: Finding) -> bool:
    return f.layer in PROPOSABLE_LAYERS and f.typ == "HOCH_ENTROPIE"


def shape(value: str) -> str:
    """Character classes only, never characters: "SN-PF4XK2LM" -> "AA-AA9AA9AA"."""
    out = []
    for c in value:
        out.append("A" if c.isupper() else "a" if c.islower() else "9" if c.isdigit()
                   else c if c in "-./_:" else "*")
    return "".join(out)
