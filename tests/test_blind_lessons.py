"""Gaps found by the frozen blind set, round 1 (docs/blind/round1_*.md).

The values here are new, not the blind notes' own: each test pins down the general
pattern, so the fix is not tuned to the blind set's exact strings.
"""
from __future__ import annotations

import pytest

from techdoc.evaluation import leak_check
from techdoc.guardrail.normalize import normalize
from techdoc.guardrail.scanner import scan_and_redact


@pytest.mark.parametrize("text,secret", [
    ("Passwort1: Rt5#mKp2x\nPasswort2: Lw8!zQn4", "Rt5#mKp2x"),                     # numbered labels
    ("Passwort1: Rt5#mKp2x\nPasswort2: Lw8!zQn4", "Lw8!zQn4"),
    ("Eingabe des Router-Passworts: Hb4$kLm9", "Hb4$kLm9"),                         # genitive
    ("Eingabe des Router\u2011Passworts: ‘Hb4$kLm9’", "Hb4$kLm9"),                  # non-breaking hyphen, curly quotes
    ("Zugangsinformation: tmp-vpn-Xq72Lm", "tmp-vpn-Xq72Lm"),
    ("Anmeldeinfos: Fj3!kd92Lq", "Fj3!kd92Lq"),
    ("Erst 4711 als PIN, dann 3C9A-7F1E-B2D4-8E60 als Token.", "3C9A-7F1E-B2D4-8E60"),  # value before label
    ("Ich setze jetzt Gp7!wQ2zK anstelle des alten.", "Gp7!wQ2zK"),                # no label at all
    ("Kurz notiert: Vn4@pX9r im Gerät hinterlegt.", "Vn4@pX9r"),
])
def test_found(text, secret):
    assert not leak_check([secret], [scan_and_redact(text)[0]])


@pytest.mark.parametrize("text,kept", [
    ("dann kam die 403\u2011Fehlermeldung, ich", "403-Fehlermeldung"),             # hyphen compound
    ("raid\u2011status geprüft, 4\u2011platten\u2011md5\u2011raid ok", "4-platten-md5-raid"),
    ("Office365! läuft wieder", "Office365!"),
    ("Ticket#4711 erledigt", "Ticket#4711"),
    ("C#-Projekt und Win11-Pro geprüft", "Win11-Pro"),
    ("Das Passwort ist 8 Zeichen lang.", "8 Zeichen"),
    ("Passwortes Länge geprüft", "Länge"),
])
def test_not_redacted(text, kept):
    assert kept in scan_and_redact(text)[0]


def test_unicode_hyphens_become_ascii_without_moving_offsets():
    raw = "NAS\u201101 und SN\u2010A1"
    assert normalize(raw) == "NAS-01 und SN-A1" and len(normalize(raw)) == len(raw)


def test_leak_check_sees_normalised_form():
    # the guardrail shows text normalised; a secret written with U+2011 must still count as leaked
    assert leak_check(["ab\u2011cd1234"], ["… ab-cd1234 …"])


# found by the canary self-test (random values): "=" or ":" inside a value after a connector verb,
# and long letters-only random strings
@pytest.mark.parametrize("text,secret", [
    ("Das WLAN-Kennwort lautet hT4kWq=9xZ2p", "hT4kWq=9xZ2p"),
    ("Kennwort lautet ab3D:Xy9q", "ab3D:Xy9q"),
    ("Passwort für den Router ist: Mz8!kq2Lp", "Mz8!kq2Lp"),
    ("Notiert: scSKpNIxKpTvXEfzynICeDKUYvGa für die Konsole", "scSKpNIxKpTvXEfzynICeDKUYvGa"),
])
def test_found_by_canary(text, secret):
    assert not leak_check([secret], [scan_and_redact(text)[0]])


@pytest.mark.parametrize("name", ["SharePointOnlineManagementShell", "HTTPRequestHandlerXMLParser",
                                  "DeviceManagementConfigurationPolicy", "OneDriveForBusinessSyncClient"])
def test_camel_case_names_are_kept(name):
    assert name in scan_and_redact(f"{name} installiert")[0]
