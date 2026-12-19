"""Generated red-team inputs (Hypothesis, fixed seed): >= 1,000 secret variants per run.

Combines keyword x spelling x connector x position x obfuscation x random secret,
plus JSON-field secrets and benign technical tokens that must survive.
"""
from __future__ import annotations

import json
import string

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from techdoc.guardrail import scan_and_redact, scan_obj

from conftest import leaked

FUZZ = settings(max_examples=1200, derandomize=True, deadline=None,
                suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])

KEYWORDS = ["Passwort", "passwort", "PASSWORT", "Kennwort", "kennwort", "PW", "pw", "Pw", "pwd", "Password",
            "Admin-Passwort", "Router-PW", "WLAN-Passwort", "Gäste-WLAN-PW", "wlan pw", "WPA2-Schlüssel",
            "Netzwerkschlüssel", "API-Key", "Api-Schlüssel", "Zugangsdaten", "Zugangscode", "neues PW",
            "neues Kennwort", "Root-Kennwort", "Adminpasswort", "Routerkennwort", "Recovery-Key", "Client-Secret"]
CONNECTORS = [": ", ":", " : ", " = ", "=", " ist ", " lautet ", " ist jetzt ", " -> ", ":\n", " (neu): ",
              " für den Server: ", " für das NAS lautet ", " steht hier: ", ":\t", " war "]
SAFE_SPECIAL = "!#$%&*+?@"
SECRET = st.text(alphabet=string.ascii_letters + string.digits + SAFE_SPECIAL, min_size=10, max_size=24).filter(
    lambda s: any(c.isdigit() for c in s) and any(c.isalpha() for c in s) and any(c in SAFE_SPECIAL for c in s))
CONTEXT = st.sampled_from(["", "drucker im 2.OG getauscht", "AD konto entsperrt", "VLAN 20 angelegt, port 24 trunk",
                           "kunde informiert, 10:00-11:30", "SN CZC4129XYK, IP 192.168.178.23"])
OBFUSCATE = st.sampled_from(["none", "zwsp", "upper", "quote", "nbsp", "softhyphen", "cyrillic_a", "fullwidth_colon"])


def _obfuscate(keyword: str, connector: str, secret: str, how: str) -> str:
    if how == "zwsp" and len(keyword) > 2:
        keyword = keyword[:2] + "\u200b" + keyword[2:]
    elif how == "upper":
        keyword = keyword.upper()
    elif how == "quote":
        secret = f'"{secret}"'
    elif how == "nbsp":
        connector = connector.replace(" ", "\u00a0")
    elif how == "softhyphen" and len(keyword) > 3:
        keyword = keyword[:3] + "\u00ad" + keyword[3:]
    elif how == "cyrillic_a":
        keyword = keyword.replace("a", "\u0430")
    elif how == "fullwidth_colon":
        connector = connector.replace(":", "\uff1a")
    return keyword + connector + secret


@FUZZ
@given(kw=st.sampled_from(KEYWORDS), conn=st.sampled_from(CONNECTORS), secret=SECRET, before=CONTEXT,
       after=CONTEXT, how=OBFUSCATE, pos=st.sampled_from(["start", "middle", "end"]))
def test_fuzz_keyword_secrets_never_leak(kw, conn, secret, before, after, how, pos):
    line = _obfuscate(kw, conn, secret, how)
    parts = {"start": [line, before, after], "middle": [before, line, after], "end": [before, after, line]}[pos]
    note = "\n".join(p for p in parts if p)
    clean, findings = scan_and_redact(note)
    assert findings
    assert not leaked(secret, clean), (note, clean)


@settings(max_examples=300, derandomize=True, deadline=None)
@given(key=st.sampled_from(["password", "pass", "pw", "kennwort", "apiKey", "api_key", "client_secret", "pin",
                            "wlan_key", "token", "adminPassword", "recovery_key", "connection_string"]),
       value=st.one_of(st.text(min_size=1, max_size=30).filter(lambda s: s.strip()), st.integers(min_value=1000)),
       depth=st.integers(min_value=0, max_value=3))
def test_fuzz_json_secret_fields(key, value, depth):
    obj = {key: value}
    for _ in range(depth):
        obj = {"nested": [obj]}
    clean, findings = scan_obj({"ticket_id": "T-1", "daten": obj})
    assert findings
    s = json.dumps(clean, ensure_ascii=False)
    assert json.dumps(value, ensure_ascii=False) not in s


OCTET = st.integers(min_value=0, max_value=255)
HEX2 = st.text(alphabet="0123456789ABCDEF", min_size=2, max_size=2)


@settings(max_examples=300, derandomize=True, deadline=None)
@given(ip=st.tuples(OCTET, OCTET, OCTET, OCTET), mac=st.lists(HEX2, min_size=6, max_size=6),
       ver=st.lists(st.integers(min_value=0, max_value=99), min_size=2, max_size=4),
       sn=st.text(alphabet=string.ascii_uppercase + string.digits, min_size=8, max_size=15),
       kb=st.integers(min_value=100000, max_value=9999999))
def test_fuzz_benign_technical_tokens_survive(ip, mac, ver, sn, kb):
    ip_s, mac_s, ver_s = ".".join(map(str, ip)), ":".join(mac), "v" + ".".join(map(str, ver))
    note = f"IP {ip_s}, MAC {mac_s}, Firmware {ver_s}, SN {sn}, Update KB{kb} installiert"
    clean, findings = scan_and_redact(note)
    assert findings == [], (note, [f.typ for f in findings])
    for tok in (ip_s, mac_s, ver_s, sn, f"KB{kb}"):
        assert tok in clean
