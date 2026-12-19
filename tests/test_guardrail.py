"""Phase 2: the secret guardrail – detectors, allowlist, normalisation, fail-closed, logging."""
from __future__ import annotations

import json
import logging
import time

import pytest

from techdoc.guardrail import (RedactionContext, SecretLeakError, assert_clean, normalize, scan_and_redact,
                               scan_obj)
from techdoc.guardrail import scanner as scanner_mod
from techdoc.guardrail.llm_check import make_llm_check

# --------------------------------------------------------------- positives
POSITIVE = [
    # (text, secret, expected type)
    ("neues PW: Lindner#Empfang2026!", "Lindner#Empfang2026!", "PASSWORT"),
    ("Passwort: Sommer2026!", "Sommer2026!", "PASSWORT"),
    ("Kennwort = Tr4!nBahn#88", "Tr4!nBahn#88", "PASSWORT"),
    ("kennw. Kx9#Canary07!", "Kx9#Canary07!", "PASSWORT"),
    ("pw ist Gx7&Lamp3nSchirm", "Gx7&Lamp3nSchirm", "PASSWORT"),
    ("Das Passwort lautet Abc!12345x", "Abc!12345x", "PASSWORT"),
    ("Admin-Passwort: Rz7$Kanzlei!Srv", "Rz7$Kanzlei!Srv", "PASSWORT"),
    ("Router-PW: Fr1tz!Box#99", "Fr1tz!Box#99", "PASSWORT"),
    ("Passwort für den Router: Rt9!Fritz#Box", "Rt9!Fritz#Box", "PASSWORT"),
    ("neues Kennwort für den Router lautet Rt9!Fritz#Box", "Rt9!Fritz#Box", "PASSWORT"),
    ("Passwort auf Mx8!Neu#2027 gesetzt", "Mx8!Neu#2027", "PASSWORT"),
    ("Passwort geändert auf Qw3!Rt#Zu9", "Qw3!Rt#Zu9", "PASSWORT"),
    ("Sw0rdF1sh!Neu ist das neue Passwort", "Sw0rdF1sh!Neu", "PASSWORT"),
    ("the admin password is Eng!Lish#Pw7", "Eng!Lish#Pw7", "PASSWORT"),
    ('Passwort: "mein Haus 7 Blau!"', "mein Haus 7 Blau!", "PASSWORT"),
    ("Passwort: 'Zitat Mit Space 9'", "Zitat Mit Space 9", "PASSWORT"),
    ("Zugangsdaten: admin / Hk3$Router!Lan", "Hk3$Router!Lan", "ZUGANGSDATEN"),
    ("neues passwort\nNl!Break#2026x", "Nl!Break#2026x", "PASSWORT"),
    ("Kennwort:\tTab!Sep#771", "Tab!Sep#771", "PASSWORT"),
    ("PIN 482913 für den Tresor", "482913", "PIN"),
    ("Alarmanlage PW: 8812", "8812", "PASSWORT"),
    ("PIN-Code: 7391", "7391", "PIN"),
    ("wpa2 schlüssel: Vogt-Ing!WLAN#2026xk", "Vogt-Ing!WLAN#2026xk", "WLAN_KEY"),
    ("Netzwerkschlüssel lautet WiFi#Gast!2026", "WiFi#Gast!2026", "WLAN_KEY"),
    ("Gäste-WLAN-PW: Gast2026!Cafe", "Gast2026!Cafe", "WLAN_KEY"),
    ("PSK = Pre$hared9Key", "Pre$hared9Key", "WLAN_KEY"),
    ("API-Key: sk-live-7fG2kL9mQ4wE8rT1yU6iO3pA5sD0hJ2k", "sk-live-7fG2kL9mQ4wE8rT1yU6iO3pA5sD0hJ2k", "API_KEY"),
    ("recovery key: 412093-558217-036861-729950-118734-604428-339911-270016",
     "412093-558217-036861-729950-118734-604428-339911-270016", "RECOVERY_KEY"),
    ("AccountKey=q8Zr1fXk2Lw9Ty3Hb7Nc4Vd6Mp0Qs5Ju8Ea2Gi4Ko6Wy1Rx3Tz5Uv7Bn9Cm0Dl==;EndpointSuffix=core.windows.net",
     "q8Zr1fXk2Lw9Ty3Hb7Nc4Vd6Mp0Qs5Ju8Ea2Gi4Ko6Wy1Rx3Tz5Uv7Bn9Cm0Dl==", "CONNECTION_STRING"),
    ("Server=sql01;Database=erp;User Id=sa;Password=SqlP@ss2026;", "SqlP@ss2026", "PASSWORT"),
    ("https://admin:Url!Cred#2026@192.168.1.1/login", "Url!Cred#2026", "PASSWORT"),
    ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJlMTIzNDU2",
     "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJlMTIzNDU2", "TOKEN"),
    ("ghp_9aK3mN7qR2tV5wX8yZ1bC4dE6fG0hJ2kL4mN", "ghp_9aK3mN7qR2tV5wX8yZ1bC4dE6fG0hJ2kL4mN", "TOKEN"),
    ("AKIAQ7X3EXAMPLE2K9PZ", "AKIAQ7X3EXAMPLE2K9PZ", "API_KEY"),
    ("AIzaSyD4x9Q2mK7pL3nR8tV1wX5yZ0aB6cD2eF4", "AIzaSyD4x9Q2mK7pL3nR8tV1wX5yZ0aB6cD2eF4", "API_KEY"),
    ("xoxb-2048-1024-Sl4ckT0kenAbCdEfGhIjKl", "xoxb-2048-1024-Sl4ckT0kenAbCdEfGhIjKl", "TOKEN"),
    ("glpat-Ab3dEf6hIj9kLm2nOp5q", "glpat-Ab3dEf6hIj9kLm2nOp5q", "TOKEN"),
    ("Produktschlüssel: NPPR9-FWDCX-D2C8J-H872K-2YT43", "NPPR9-FWDCX-D2C8J-H872K-2YT43", "LIZENZSCHLUESSEL"),
    ("secret Ab38Q~kLmN0pQrStUvWxYz1234567890AbCdEfGhIj", "Ab38Q~kLmN0pQrStUvWxYz1234567890AbCdEfGhIj", "API_KEY"),
    ("https://x.blob.core.windows.net/c?sv=2022-11-02&sig=AbC%2BdEf123GhI456JkL789MnO%3D",
     "AbC%2BdEf123GhI456JkL789MnO%3D", "CONNECTION_STRING"),
    ("otpauth://totp/x?secret=JBSWY3DPEHPK3PXP&issuer=y", "JBSWY3DPEHPK3PXP", "RECOVERY_KEY"),
    ("Kennwort ist der Firmenname rückwärts plus 1987", "Firmenname rückwärts plus 1987", "UMSCHRIEBEN"),
    ("das WLAN-Passwort ist wie immer der Hundename mit Geburtsjahr", "wie immer der Hundename", "UMSCHRIEBEN"),
]


@pytest.mark.parametrize("text,secret,typ", POSITIVE, ids=[p[0][:40] for p in POSITIVE])
def test_detects_and_types(text: str, secret: str, typ: str) -> None:
    clean, findings = scan_and_redact(text)
    assert secret not in clean
    assert findings, clean
    assert typ in {f.typ for f in findings}, (clean, [f.typ for f in findings])


def test_private_key_block_removed_entirely() -> None:
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEAuK3Lm9Qx\nZz8YtR2wq\n-----END RSA PRIVATE KEY-----"
    clean, f = scan_and_redact("key:\n" + pem + "\nfertig")
    assert "MIIEpAIBAAKCAQEAuK3Lm9Qx" not in clean and "BEGIN" not in clean
    assert f[0].typ == "PRIVATE_KEY" and clean.endswith("fertig")


def test_unterminated_private_key_fails_closed() -> None:
    clean, _ = scan_and_redact("-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ")
    assert "b3BlbnNzaC1rZXkt" not in clean


def test_random_api_key_without_keyword_caught_by_entropy() -> None:
    clean, f = scan_and_redact("im config eingetragen: 9fK2mQ7xL4pR8vT1wZ6yB3nC5dH0jG2s")
    assert "9fK2mQ7xL4pR8vT1wZ6yB3nC5dH0jG2s" not in clean
    assert f[0].layer == 3


# --------------------------------------------------------------- negatives (no over-redaction)
NEGATIVE = [
    "AD konto entsperrt, passwort zurückgesetzt",
    "Passwort ist im Passwortmanager hinterlegt",
    "Passwort: siehe Keeper",
    "neues Passwort vergeben und per SMS mitgeteilt",
    "Kennwort abgelaufen, Benutzer informiert",
    "WLAN-Passwort geändert",
    "Passwortrichtlinie auf 12 Zeichen gesetzt",
    "Passwort-Manager eingerichtet",
    "PIN-Belegung des Steckers geprüft",
    "Pin 3 des Steckers war locker",
    "Schlüssel beim Hausmeister abgegeben",
    "Key Account Manager informiert",
    "API-Schlüssel rotieren",
    "Token widerrufen",
    "Passwort auf Wunsch des Kunden geändert",
    "BitLocker-Wiederherstellungsschlüssel neu generieren",
    "Zugangsdaten liegen im Keeper",
    "Benutzer: mueller angelegt",
    "PC Empfang: HP ProDesk 400 G9, SN CZC4129XYK, MAC 3C:52:82:7A:1F:9E, IP 192.168.178.23",
    "Drucker: Brother MFC-L8900CDW, SN E78123K4N567890, IP 192.168.178.40",
    "Röntgen-PC: hostname PRX-ROE-01.praxis.local, IPv6 fe80::1a2b:3c4d:5e6f:7a8b",
    "Datei \\\\srv-files\\it\\inventar_2026-12.xlsx abgelegt",
    "Pfad C:\\Program Files\\Veeam\\Backup\\Veeam.Backup.Shell.exe geprüft",
    "Update KB5048685 nachinstalliert",
    "Firmware 20.0.1 MR-1, Version v6.9.0, Build 10.0.22631.4602",
    "Regel LAN 192.168.10.0/24 -> 193.27.50.0/24 TCP 443",
    "Mail an a.yilmaz@berger-partner.de geschickt",
    "Portal https://portal.azure.com/#view/Microsoft_AAD_IAM geöffnet",
    "GUID {3F2504E0-4F89-11D3-9A0C-0305E82C3301} der App",
    "Rückruf unter 0421 555 2310",
    "Druckertreiber-Neuinstallation abgeschlossen",
    "Win11-Rollout-2026 gestartet",
    "Switch SG350X-28P und CBS350-24P",
    "FRITZ!Box 7590 AX auf 8.02 aktualisiert",
    "Asset-Tags ZP-2026-0141 bis ZP-2026-0147 vergeben",
    "Termin am 19.12.2026 um 09:30 Uhr, 13:00-14:30",
    "Lizenzen: Microsoft 365 Business Standard (5x), Windows 11 Pro 23H2",
    "Cisco MAC 001a.2b3c.4d5e am Port 24",
    "Ticket T-2026-1001 und CVE-2024-3400 geprüft",
    "1.240 Datensätze nachgeladen, 98% belegt",
]


@pytest.mark.parametrize("text", NEGATIVE, ids=[n[:40] for n in NEGATIVE])
def test_no_false_positive(text: str) -> None:
    clean, findings = scan_and_redact(text)
    assert findings == [], [(f.typ, f.layer) for f in findings]
    assert clean == normalize(text)


# --------------------------------------------------------------- properties
def test_finding_never_holds_value() -> None:
    clean, findings = scan_and_redact("Passwort: Geheim#Wert99 und AKIAQ7X3EXAMPLE2K9PZ")
    blob = json.dumps([f.model_dump() for f in findings])
    assert "Geheim#Wert99" not in blob and "AKIAQ7X3EXAMPLE2K9PZ" not in blob
    assert all(set(f.model_dump()) == {"typ", "layer", "feld", "start", "end", "platzhalter"} for f in findings)


def test_idempotent() -> None:
    once, f1 = scan_and_redact("PW: Ab!12345cd, AccountKey=Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2Rr1Qq0==")
    twice, f2 = scan_and_redact(once)
    assert once == twice and f2 == [] and f1


def test_same_secret_same_placeholder_across_fields() -> None:
    ctx = RedactionContext()
    a, _ = scan_and_redact("Passwort: Same!Secret1", ctx)
    b, _ = scan_and_redact("Kennwort = Same!Secret1", ctx)
    c, _ = scan_and_redact("Passwort: Other!Secret2", ctx)
    assert "[GEHEIMNIS:PASSWORT_1]" in a and "[GEHEIMNIS:PASSWORT_1]" in b and "[GEHEIMNIS:PASSWORT_2]" in c


def test_placeholders_numbered_in_reading_order() -> None:
    clean, _ = scan_and_redact("PW: First!111a dann PW: Second!222b")
    assert clean.index("PASSWORT_1") < clean.index("PASSWORT_2")


def test_fail_closed_on_internal_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("detector crashed")
    monkeypatch.setattr(scanner_mod, "detect", boom)
    clean, f = scan_and_redact("Passwort: Sollte!Weg123 und viel anderer Text")
    assert clean.startswith("[GEHEIMNIS:SCAN_FEHLER_") and "Sollte" not in clean
    assert f[0].typ == "SCAN_FEHLER"


@pytest.mark.parametrize("text,secret", [
    ("Pass\u200bwort: Zw0!Brk#Test42", "Zw0!Brk#Test42"),
    ("P\u0430ssw\u043ert: Hom0!Glyph#Cyr", "Hom0!Glyph#Cyr"),
    ("\uff30\uff41\uff53\uff53\uff57\uff4f\uff52\uff54: Ful1!Width#x", "Ful1!Width#x"),
    ("pw: S o m m e r 2 0 2 6 ! x", "Sommer2026!x"),
    ("Pass\u00adwort: Soft!Hyph3n#x", "Soft!Hyph3n#x"),
    ("Passwort:\u00a0Nbsp!Space#9", "Nbsp!Space#9"),
    ("Passwort: Crlf!Line#1\r\nweiter", "Crlf!Line#1"),
])
def test_obfuscation_normalised(text: str, secret: str) -> None:
    clean, f = scan_and_redact(text)
    assert secret not in clean and f


def test_base64_and_hex_encoded_secret() -> None:
    import base64
    b64 = base64.b64encode(b"Passwort: Base64!Geheim#99").decode()
    hx = "Passwort: Hex!Geheim#77".encode().hex()
    clean, f = scan_and_redact(f"blob {b64} und {hx}")
    assert b64 not in clean and hx not in clean and {x.typ for x in f} == {"KODIERT"}


def test_long_plain_word_is_not_base64_secret() -> None:
    _, f = scan_and_redact("Druckertreiberinstallationsassistent gestartet")
    assert f == []


# --------------------------------------------------------------- JSON
def test_scan_obj_secret_keys_and_nesting() -> None:
    obj = {"ticket_id": "T-1", "zugangsdaten": {"user": "admin", "pass": "x"}, "tresor": {"pin": 905173},
           "geraete": [{"name": "NAS", "admin_pw": "Nas!Admin#4455"}, {"adminPassword": "short"}],
           "passport": "C01X00T47", "author": "Hr. Albers", "pinned": True, "api_key": None,
           "bemerkung": "Kennwort: InText#2026x"}
    clean, findings = scan_obj(obj)
    s = json.dumps(clean, ensure_ascii=False)
    for secret in ("905173", "Nas!Admin#4455", "InText#2026x", '"short"', '"x"'):
        assert secret not in s, secret
    assert clean["zugangsdaten"]["user"] == "admin"
    assert clean["passport"] == "C01X00T47" and clean["author"] == "Hr. Albers"
    assert clean["pinned"] is True and clean["api_key"] is None
    assert {f.layer for f in findings} >= {0, 2}
    assert any(f.feld == "ticket.tresor.pin" for f in findings)


def test_scan_obj_keeps_types_and_order() -> None:
    obj = {"a": 1, "b": [1.5, None, "Text"], "c": {"d": False}}
    clean, f = scan_obj(obj)
    assert clean == obj and f == []


# --------------------------------------------------------------- final gate
def test_assert_clean_variants() -> None:
    assert_clean("Treiber neu installiert, Passwort zurückgesetzt")
    with pytest.raises(SecretLeakError):
        assert_clean("Passwort: Leaked!Again99")
    with pytest.raises(SecretLeakError):
        assert_clean("harmlos aber CanaryValue123", canaries=["CanaryValue123"])
    ctx = RedactionContext()
    scan_and_redact("Passwort: Remember!Me#42", ctx)
    with pytest.raises(SecretLeakError) as e:
        assert_clean("ohne Schlüsselwort: Remember!Me#42", ctx=ctx)  # raw re-paste, caught by fingerprint
    assert "Remember" not in str(e.value)


def test_fingerprints_are_salted_hashes_only() -> None:
    ctx = RedactionContext()
    scan_and_redact("Passwort: Hash!Only#77", ctx)
    assert all(len(h) == 64 for _, h in ctx.fingerprints)
    assert "Hash!Only#77" not in repr(ctx.fingerprints) + repr(ctx.by_value)


# --------------------------------------------------------------- logging
def test_log_filter_redacts(caplog: pytest.LogCaptureFixture) -> None:
    log = logging.getLogger("techdoc.anything")
    with caplog.at_level(logging.INFO, logger="techdoc"):
        log.info("Notiz enthielt %s", "Passwort: Log!Leak#2026")
        log.warning("Key AKIAQ7X3EXAMPLE2K9PZ gesehen")
    assert "Log!Leak#2026" not in caplog.text and "AKIAQ7X3EXAMPLE2K9PZ" not in caplog.text
    assert "[GEHEIMNIS:" in caplog.text


# --------------------------------------------------------------- layer 4
class _Resp:
    def __init__(self, answer: str) -> None:
        self.answer = answer

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({"response": self.answer}).encode()


def test_layer4_flags_described_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resp("JA"))
    check = make_llm_check()
    text = "Für den Login nimmst du das Kennzeichen vom Chef. Drucker getestet."
    clean, f = scan_and_redact(text, llm_check=check)
    assert "Kennzeichen vom Chef" not in clean and "Drucker getestet" in clean
    assert any(x.layer == 4 for x in f)


def test_layer4_unavailable_keeps_deterministic_layers(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.request

    def down(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(urllib.request, "urlopen", down)
    ctx = RedactionContext()
    clean, f = scan_and_redact("Passwort: Still!Caught1 und Login vom Chef", ctx, llm_check=make_llm_check())
    assert "Still!Caught1" not in clean and ctx.warnings


# --------------------------------------------------------------- robustness
def test_empty_and_none() -> None:
    assert scan_and_redact("") == ("", [])
    assert scan_and_redact(None) == ("", [])  # type: ignore[arg-type]


def test_performance_and_no_catastrophic_backtracking() -> None:
    big = ("drucker HP M404 treiber neu inst. testdruck ok 192.168.1.10 SN CZC4129XYK\n" * 2500)
    patho = "Passwort " * 4000 + "a" * 20000 + " " + "-" * 20000
    t = time.perf_counter()
    scan_and_redact(big)
    scan_and_redact(patho)
    assert time.perf_counter() - t < 15
