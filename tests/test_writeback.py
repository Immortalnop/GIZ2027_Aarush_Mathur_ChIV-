"""Phase 5: approval gate, mock Dynamics server, outbox, audit log."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from techdoc.adapters import RuleBasedAdapter
from techdoc.dynamics import DynamicsClient, OutboxStore, WriteBlocked, build_payload, safe_id
from techdoc.mock_server import create_app
from techdoc.models import Eintrag, Herkunft
from techdoc.pipeline import approve, edit_rate, run_pipeline

from conftest import SCENARIOS, read_all

S01 = next(c for c in SCENARIOS if c.id == "S01")
S07 = next(c for c in SCENARIOS if c.id == "S07")


def _draft(case, cfg):
    return run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)


def test_clean_approval_writes_payload_and_audit(cfg, tmp_path):
    d = _draft(S01, cfg)
    res = approve(d, approver="M. Keller", cfg=cfg)
    out = Path(res.pfad)
    assert res.status == "geschrieben" and res.ziel == "file" and out.exists()
    assert out.parent == tmp_path / "outbox"
    stored = json.loads(out.read_text(encoding="utf-8"))
    assert stored["msdyn_name"] == "T-2026-1001" and stored["techdoc_meta"]["approved_by"] == "M. Keller"
    audit = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(audit) == 1 and json.loads(audit[0])["ticket_id"] == "T-2026-1001"


@pytest.mark.parametrize("pasted", ["Passwort: Lindner#Empfang2026!", "Lindner#Empfang2026!",
                                    "neues pw Lindner#Empfang2026! notiert", "AKIAQ7X3EXAMPLE2K9PZ"])
def test_secret_pasted_during_editing_blocks_write(cfg, tmp_path, pasted):
    d = _draft(S07, cfg)
    edited = d.bericht.model_copy(deep=True)
    edited.aenderungen.append(Eintrag(text=f"Neues Passwort {pasted}", herkunft=Herkunft.TECHNIK))
    with pytest.raises(WriteBlocked) as e:
        approve(d, edited, approver="Test", cfg=cfg)
    assert "Lindner#Empfang2026!" not in str(e.value) and "AKIA" not in str(e.value)
    assert not (tmp_path / "outbox").exists()


def test_raw_repaste_without_keyword_caught_by_fingerprint(cfg):
    d = _draft(S07, cfg)
    edited = d.bericht.model_copy(deep=True)
    edited.arbeiten[0].text += " Lindner#Empfang2026!"
    with pytest.raises(WriteBlocked) as e:
        approve(d, edited, approver="T", cfg=cfg)
    assert any("Geheimnis" in r for r in e.value.reasons)


def test_audit_line_has_no_content(cfg, tmp_path):
    d = _draft(S07, cfg)
    approve(d, approver="Test", cfg=cfg)
    line = (tmp_path / "logs" / "audit.jsonl").read_text(encoding="utf-8")
    entry = json.loads(line)
    assert set(entry) == {"ts", "ticket_id", "approver", "approver_id", "approver_rolle", "adapter", "target", "status", "payload_sha256", "queue_job",
                          "secrets_redacted", "secret_types", "removed_unsupported", "edit_rate",
                          "unassigned_entries"}
    for e in d.bericht.arbeiten:
        assert e.text not in line
    assert "Lindner#Empfang2026!" not in line


def test_blocks_empty_report_and_missing_approver(cfg):
    s05 = next(c for c in SCENARIOS if c.id == "S05")
    d = _draft(s05, cfg)
    with pytest.raises(WriteBlocked, match="leer"):
        approve(d, approver="T", cfg=cfg)
    with pytest.raises(WriteBlocked, match="Freigebende"):
        approve(_draft(S01, cfg), approver="   ", cfg=cfg)


def test_ticket_header_locked_during_edit(cfg):
    d = _draft(S01, cfg)
    edited = d.bericht.model_copy(deep=True)
    edited.kunde, edited.ticket_id = "Andere Firma", "T-HACK"
    res = approve(d, edited, approver="T", cfg=cfg)
    assert res.payload["msdyn_name"] == "T-2026-1001" and res.payload["msdyn_serviceaccount_name"] == S01.ticket["kunde"]


def test_dict_edit_with_plain_strings(cfg):
    d = _draft(S01, cfg)
    res = approve(d, {"arbeiten": ["Druckertreiber neu installiert", "  "], "aenderungen": [], "folgeaufgaben": []},
                  approver="T", cfg=cfg)
    assert [e["text"] for e in res.payload["techdoc_bericht"]["arbeiten"]] == ["Druckertreiber neu installiert"]
    assert res.payload["techdoc_bericht"]["arbeiten"][0]["herkunft"] == "technik"


def test_idempotent_and_versioned(cfg, tmp_path):
    d = _draft(S01, cfg)
    r1 = approve(d, approver="T", cfg=cfg)
    r2 = approve(d, approver="T", cfg=cfg)
    assert r1.status == "geschrieben" and r2.status == "unveraendert" and r1.workorder_id == r2.workorder_id
    edited = d.bericht.model_copy(deep=True)
    edited.arbeiten.append(Eintrag(text="Kunde eingewiesen", herkunft=Herkunft.TECHNIK))
    r3 = approve(d, edited, approver="T", cfg=cfg)
    assert r3.status == "geschrieben" and len(list((tmp_path / "outbox" / "history").glob("*.json"))) == 1


@pytest.mark.parametrize("bad_id", ["../../etc/passwd", "..\\..\\win.ini", "/abs/path", "T 1/2:3*?", "", "...."])
def test_path_traversal_and_odd_ids(tmp_path, bad_id):
    sid = safe_id(bad_id)
    assert "/" not in sid and "\\" not in sid and ".." not in sid and sid
    store = OutboxStore(tmp_path / "outbox")
    p = build_payload(__import__("techdoc.models", fromlist=["Bericht"]).Bericht(ticket_id=bad_id or "x"),
                      approver="T", adapter="x", redaction_count=0, edit_rate=0)
    _, path, _ = store.save(p)
    assert path.resolve().parent == (tmp_path / "outbox").resolve()


def test_concurrent_writes_stay_valid(tmp_path):
    store = OutboxStore(tmp_path / "o")
    from techdoc.models import Bericht
    errors = []

    def worker(i):
        try:
            b = Bericht(ticket_id="T-SAME", arbeiten=[Eintrag(text=f"Eintrag {i}", quelle="x")])
            store.save(build_payload(b, approver="T", adapter="x", redaction_count=0, edit_rate=0))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    json.loads((tmp_path / "o" / "T-SAME.json").read_text(encoding="utf-8"))
    assert len(list((tmp_path / "o" / "history").glob("*.json"))) == 11


def test_edit_rate():
    from techdoc.models import Bericht
    a = Bericht(ticket_id="T", arbeiten=[Eintrag(text="a"), Eintrag(text="b")])
    assert edit_rate(a, a) == 0.0
    b = Bericht(ticket_id="T", arbeiten=[Eintrag(text="a"), Eintrag(text="c")])
    assert edit_rate(a, b) == 0.5
    assert edit_rate(a, Bericht(ticket_id="T")) == 1.0


# ---------------------------------------------------------------- mock server
@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "srv"))


URL = "/api/data/v9.2/msdyn_workorders"


def _payload(text="Treiber installiert"):
    from techdoc.models import Bericht
    return build_payload(Bericht(ticket_id="T-SRV", arbeiten=[Eintrag(text=text, quelle="x")]),
                         approver="T", adapter="x", redaction_count=0, edit_rate=0)


def test_server_accepts_clean_and_is_idempotent(client, tmp_path):
    r = client.post(URL, json=_payload())
    assert r.status_code == 201 and r.headers["OData-EntityId"].startswith(URL)
    wid = r.json()["msdyn_workorderid"]
    assert client.post(URL, json=_payload()).status_code == 200
    assert client.get(f"{URL}/{wid}").json()["msdyn_name"] == "T-SRV"
    assert client.get(URL).json()["value"][0]["msdyn_workorderid"] == wid
    assert client.get(f"{URL}/nope").status_code == 404
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("dirty", ["Passwort: Server!Side#99", "AccountKey=Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2Rr1Qq0==",
                                   "ghp_9aK3mN7qR2tV5wX8yZ1bC4dE6fG0hJ2kL4mN"])
def test_server_rejects_dirty_payload(client, tmp_path, dirty):
    r = client.post(URL, json=_payload(f"Eintrag {dirty}"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "SecretDetected"
    assert "Server!Side#99" not in r.text and "ghp_9aK3" not in r.text
    assert not (tmp_path / "srv").exists() or not list((tmp_path / "srv").glob("*.json"))


def test_server_input_errors(client, monkeypatch):
    assert client.post(URL, content=b"{kein json").status_code == 400
    assert client.post(URL, json={"msdyn_name": "x"}).status_code == 422
    assert client.post(URL, content=b"{" + b" " * 1_100_000 + b"}").status_code == 413
    monkeypatch.setenv("TECHDOC_MOCK_TOKEN", "s3cr3t-token")
    assert client.post(URL, json=_payload()).status_code == 401
    assert client.post(URL, json=_payload(), headers={"Authorization": "Bearer s3cr3t-token"}).status_code in (200, 201)


def test_http_client_uses_server_and_falls_back(cfg, tmp_path, monkeypatch):
    import httpx
    app_client = TestClient(create_app(tmp_path / "srv"))

    def fake_post(url, json=None, timeout=None):
        return app_client.post(URL, json=json)
    monkeypatch.setattr(httpx, "post", fake_post)
    c = DynamicsClient({"dynamics": {"mode": "http", "url": "http://mock" + URL}}, tmp_path / "unused")
    wid, target, path, status = c.send(_payload())
    assert target == "http" and status == "geschrieben" and Path(path).exists()

    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", down)
    with pytest.raises(WriteBlocked, match="nicht erreichbar"):
        DynamicsClient({"dynamics": {"mode": "http", "url": "http://x"}}, tmp_path / "o").send(_payload())
    _, target, path, _ = DynamicsClient({"dynamics": {"mode": "auto", "url": "http://x"}}, tmp_path / "o").send(_payload())
    assert target == "file" and Path(path).exists()


def test_server_rejection_surfaces_as_write_blocked(cfg, tmp_path, monkeypatch):
    import httpx
    app_client = TestClient(create_app(tmp_path / "srv"))
    monkeypatch.setattr(httpx, "post", lambda url, json=None, timeout=None: app_client.post(URL, json=json))
    c = DynamicsClient({"dynamics": {"mode": "http", "url": "http://mock"}}, tmp_path / "o")
    # the client's egress gate stops it before anything is sent …
    with pytest.raises(WriteBlocked, match="dynamics-http"):
        c.send(_payload("Passwort: Bypass!Client#1"))
    # … and the server still rejects it on its own if a client skipped the gate
    r = app_client.post(URL, json=_payload("Passwort: Bypass!Client#1"))
    assert r.status_code == 422
    assert "Bypass!Client#1" not in read_all(tmp_path)


def test_fingerprint_catches_low_entropy_secret_no_detector_would_find(cfg):
    """'sonnenblume' is an ordinary word: only the fingerprint of the original finding can block it."""
    from techdoc.guardrail import RedactionContext, scan_and_redact
    assert scan_and_redact("Test sonnenblume", RedactionContext())[1] == []
    d = run_pipeline("router neu gestartet, neues passwort: sonnenblume", {"ticket_id": "T-9"}, RuleBasedAdapter(), cfg)
    edited = d.bericht.model_copy(deep=True)
    edited.arbeiten.append(Eintrag(text="Test sonnenblume", herkunft=Herkunft.TECHNIK))
    with pytest.raises(WriteBlocked, match="wieder eingefügt"):
        approve(d, edited, approver="T", cfg=cfg)
