"""Default passwords, product names and export artefacts found with public datasets.

The rules below came out of scripts/benchmark_datasets.py (DefaultCreds, 13k German
support tickets, 300 Zenodo IT tickets). Every case is pinned here so the suite does not
need the downloads; the last test re-runs the real benchmark when the data is present.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from techdoc.guardrail.defaults import UNMISTAKABLE, default_passwords, is_default_password
from techdoc.guardrail.normalize import normalize
from techdoc.guardrail.scanner import scan_and_redact

ROOT = Path(__file__).resolve().parents[1]


def red(text: str) -> str:
    return scan_and_redact(text)[0]


# ------------------------------------------------------------------ bundled list
def test_bundled_list_loads_with_licence():
    words = default_passwords()
    assert len(words) > 1000 and {"admin", "1234", "changeme", "ubnt"} <= words
    raw = (ROOT / "src/techdoc/resources/default_passwords.txt").read_text("utf-8")
    assert "MIT License" in raw and "Ihebski" in raw          # licence notice must travel with the list
    assert not any(" " in w or w.startswith("<") for w in words)
    assert UNMISTAKABLE <= words


@pytest.mark.parametrize("value,user,expected", [
    ("admin", "admin", True),          # same as user
    ("mueller", "mueller", True),      # same as user, not even listed
    ("1234", "admin", True),           # listed, not a plain word
    ("!admin", "x", True),
    ("changeme", None, True),          # unmistakable
    ("admin123", None, True),
    ("user", "admin", False),          # role pair "admin/user"
    ("access", "admin", False),        # listed but an ordinary word
    ("admin", None, False),            # plain word without a user
    ("1988", None, False),             # listed year, no user
    ("1000", None, False),             # round count: "Passwort - 1000 Nutzer"
    ("1234", None, True),              # listed number after a keyword
    ("geheim", None, False),           # "Kennwort geheim halten"
    ("abc", "abc", False),             # too short
])
def test_is_default_password(value, user, expected):
    assert is_default_password(value, user=user) is expected


# ------------------------------------------------------------------ caught
@pytest.mark.parametrize("text,secret", [
    ("Router-Login: admin/admin", "admin"),
    ("Login: root/root", "root"),
    ("Zugang admin/1234", "1234"),
    ("Login: admin/admin!", "admin!"),
    ("Router-Login: admin/Sommer2026!", "Sommer2026!"),
    ("Passwort - changeme", "changeme"),
    ("WLAN-Key - admin123", "admin123"),
    ("pw changeme gesetzt", "changeme"),
    ("Admin-Passwort - 1234", "1234"),
])
def test_default_password_redacted(text, secret):
    out = red(text)
    tail = out[out.index("/") + 1:] if "/" in text else out
    assert secret not in tail and "[GEHEIMNIS:" in out


def test_trailing_exclamation_mark_is_redacted_too():
    # used to leave "!" behind: one character of the password visible
    assert red("Router-Login: admin/Sommer2026!").endswith("]")


# ------------------------------------------------------------------ not flagged
@pytest.mark.parametrize("text", [
    "Account admin/user getrennt",
    "Account Admin/User anlegen",
    "Zugang: Kunde/Server",
    "Login Web/App geprüft",
    "Kennwort geheim halten",
    "Passwort - 2024 zuletzt geändert",
    "Passwort - 1000 Nutzer betroffen",
    "Problem mit dem TL-R600VPN-Gerät gemeldet",
    "TSP143III-Drucker fällt am Verkaufsschalter aus",
    "Elevate360-Reservierungssystem nicht erreichbar",
    "FlightRadar24-System ausgefallen",
    "Firmware des HP-M404dn-Druckers aktualisiert",
    "[cid:image001.png@01D42330.6C387A30]",
    "Permissions for read/write extensionAttribute10",
])
def test_no_false_alarm(text):
    assert red(text) == normalize(text)


def test_random_token_glued_to_device_noun_still_caught():
    assert "k9Xm2Pq7LrT5" not in red("k9Xm2Pq7LrT5-Gerät neu eingerichtet")


# ------------------------------------------------------------------ normalisation
def test_html_breaks_and_escaped_umlauts_normalised():
    assert normalize("CO2-Berichten.<br>Das Problem<BR/>x") == "CO2-Berichten.\nDas Problem\nx"
    assert normalize("unerl\\u00e4sslich, Stra\\u00dfe") == "unerlässlich, Straße"
    assert normalize(r"C:\users\u1234\daten") == r"C:\users\u1234\daten"   # outside À-ÿ: untouched
    assert red("unerl\\u00e4sslich und Betriebsst\\u00f6rungen") == "unerlässlich und Betriebsstörungen"


def test_secret_after_br_still_caught():
    assert "Xq7!pLm2#Rt9" not in red("Neuer Zugang<br>Passwort: Xq7!pLm2#Rt9")


# ------------------------------------------------------------------ real benchmark
@pytest.mark.skipif(not (ROOT / "data/external/tickets_de/tickets_de.csv").exists(),
                    reason="run scripts/fetch_datasets.py to download the corpora")
def test_benchmark_on_downloaded_data():
    spec = importlib.util.spec_from_file_location("bench", ROOT / "scripts/benchmark_datasets.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    for r in bench.false_alarms(show=False):
        assert r["flagged"] / r["n"] < 0.005, r          # under 0.5 % of tickets
    rc = {r["template"]: r["caught"] / r["n"] for r in bench.recall(bench.default_pairs())}
    assert rc["Passwort: {p}"] > 0.98 and rc["Router-Login: {u}/{p}"] > 0.6


# ------------------------------------------------------------------ pre-existing leak found by the benchmark
@pytest.mark.parametrize("text,secret", [
    ("Zugangsdaten: sa / 42Emerson42Eme", "42Emerson42Eme"),   # user too short: was dropped with its password
    ("Zugangsdaten: login / 8429", "8429"),                    # user is a filler word: same
    ("Zugangsdaten: 2 / operator", "operator"),
])
def test_pair_with_short_or_filler_user_is_redacted(text, secret):
    assert secret not in red(text)


@pytest.mark.parametrize("text", [
    "Passwort: siehe Doku / Keeper",
    "Zugangsdaten im Keeper / Tresor hinterlegt",
    "Zugangsdaten Web/App geprüft",
])
def test_pair_rule_leaves_prose_alone(text):
    assert red(text) == text
