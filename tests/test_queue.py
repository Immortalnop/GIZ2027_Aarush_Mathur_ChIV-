"""Send queue, throttling and retries (item 9). The real mock app runs in-process (TestClient)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from techdoc.adapters import RuleBasedAdapter
from techdoc.dynamics import DynamicsClient, TransientError, WriteBlocked
from techdoc.mock_server import create_app
from techdoc.outbox_queue import OutboxQueue, queue_path
from techdoc.pipeline import approve, run_pipeline

from conftest import ALL_CASES, SCENARIOS, read_all

URL = "/api/data/v9.2/msdyn_workorders"


@pytest.fixture
def mock(tmp_path, monkeypatch):
    """Route httpx.post to an in-process mock limited to 3 requests per second."""
    app = create_app(tmp_path / "srv", limit="3/1")
    tc = TestClient(app)
    lock = threading.Lock()

    def post(url, json=None, timeout=None):
        with lock:                          # TestClient is not thread-safe
            return tc.post(URL, json=json)
    monkeypatch.setattr(httpx, "post", post)
    return app


def http_cfg(cfg):
    cfg["dynamics"].update(mode="http", url="http://mock" + URL)
    return cfg


def _draft(cfg, case=None):
    c = case or SCENARIOS[0]
    return c, run_pipeline(c.note, c.ticket, RuleBasedAdapter(), cfg)


EDIT = {"arbeiten": ["Vor Ort geprüft und dokumentiert"]}     # a technician's entry: never an empty report


def test_mock_answers_429_with_retry_after(tmp_path):
    tc = TestClient(create_app(tmp_path / "srv", limit="2/60"))
    p = {"msdyn_name": "T-1", "msdyn_workordersummary": "x", "techdoc_bericht": {}, "techdoc_meta": {}}
    codes = [tc.post(URL, json=p | {"msdyn_name": f"T-{i}"}).status_code for i in range(3)]
    assert codes[:2] == [201, 201] and codes[2] == 429
    r = tc.post(URL, json=p)
    assert r.status_code == 429 and 1 <= int(r.headers["Retry-After"]) <= 60


def test_client_waits_out_short_throttling(cfg, mock):
    client = DynamicsClient(http_cfg(cfg), "unused")
    slept = []
    client.sleep = lambda s: (slept.append(s), time.sleep(s))
    _, d = _draft(cfg)
    results = [approve(d, EDIT, approver="T", cfg=cfg, client=client).status for _ in range(1)]
    for c in SCENARIOS[1:5]:
        _, dd = _draft(cfg, c)
        results.append(approve(dd, EDIT, approver="T", cfg=cfg, client=client).status)
    assert set(results) == {"geschrieben"} and client.throttled >= 1 and slept and all(s >= 1 for s in slept)


def test_long_throttling_queues_then_worker_delivers(cfg, mock, tmp_path):
    cfg = http_cfg(cfg)
    cfg["dynamics"]["max_inline_wait_s"] = 0           # never wait in place
    client = DynamicsClient(cfg, "unused")
    statuses = []
    for c in SCENARIOS[:6]:
        _, d = _draft(cfg, c)
        statuses.append(approve(d, EDIT, approver="T", cfg=cfg, client=client).status)
    assert statuses.count("geschrieben") == 3 and statuses.count("in_warteschlange") == 3
    q = OutboxQueue(queue_path(cfg))
    assert q.stats()["pending"] == 3
    r = q.drain(DynamicsClient(cfg, "unused"), wait=True, timeout_s=30)
    assert r["pending"] == 0 and r["sent_total"] == 6 and r["failed_total"] == 0
    assert len(list((tmp_path / "srv").glob("*.json"))) == 6


def test_delivered_payloads_are_removed_from_the_queue(cfg, tmp_path):
    _, d = _draft(cfg)
    approve(d, EDIT, approver="T", cfg=cfg)
    db = sqlite3.connect(queue_path(cfg))
    assert db.execute("SELECT COUNT(*) FROM jobs WHERE payload IS NOT NULL").fetchone()[0] == 0
    assert db.execute("SELECT status FROM jobs").fetchone()[0] == "sent"


def test_rejection_goes_to_failed_queue_and_can_be_retried(cfg, tmp_path, monkeypatch):
    cfg = http_cfg(cfg)
    monkeypatch.setattr(httpx, "post", lambda url, json=None, timeout=None:
                        httpx.Response(422, json={"error": {"message": "ValidationFailed"}}))
    _, d = _draft(cfg)
    with pytest.raises(WriteBlocked, match="422"):
        approve(d, EDIT, approver="T", cfg=cfg)
    q = OutboxQueue(queue_path(cfg))
    (job,) = q.jobs("failed")
    assert "422" in job["last_error"]
    assert q.retry(job["id"]) and q.stats()["pending"] == 1
    tc = TestClient(create_app(tmp_path / "srv"))
    monkeypatch.setattr(httpx, "post", lambda url, json=None, timeout=None: tc.post(URL, json=json))
    assert q.drain(DynamicsClient(cfg, "x"))["sent"] == 1
    assert not q.retry(job["id"])                      # already delivered


def test_unreachable_server_queues_in_http_mode(cfg, monkeypatch):
    cfg = http_cfg(cfg)

    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", down)
    _, d = _draft(cfg)
    res = approve(d, EDIT, approver="T", cfg=cfg, client=_no_sleep(DynamicsClient(cfg, "x")))
    assert res.status == "in_warteschlange" and res.ziel == "warteschlange"
    assert any("Warteschlange" in h for h in res.hinweise)


def _no_sleep(c):
    c.sleep = lambda s: None
    return c


def test_gives_up_after_max_attempts(tmp_path):
    q = OutboxQueue(tmp_path / "q.sqlite3", max_attempts=2)
    job = q.enqueue("T-1", {"msdyn_name": "T-1"}, "abc")

    class Busy:
        def send(self, payload):
            raise TransientError("busy", retry_after=0)
    q.deliver(job, Busy())
    q._set(job, next_try=0)
    assert q.deliver(job, Busy())["status"] == "failed"


def test_backoff_honours_retry_after_and_grows():
    q = OutboxQueue.__new__(OutboxQueue)
    assert q.backoff(1, 0) == 2 and q.backoff(3, 0) == 8 and q.backoff(1, 30) == 30 and q.backoff(20, 0) == 300


def test_same_approval_twice_is_one_job(tmp_path):
    q = OutboxQueue(tmp_path / "q.sqlite3")
    assert q.enqueue("T-1", {"a": 1}, "h") == q.enqueue("T-1", {"a": 1}, "h")


def test_concurrent_approvals_under_throttling_no_loss_no_leak(cfg, mock, tmp_path):
    """15 approvals at once against a 3/s mock: every report arrives exactly once, nothing leaks."""
    cfg = http_cfg(cfg)
    cases = [c for c in ALL_CASES if c.kind == "scenario"] + [c for c in ALL_CASES if c.kind == "variant"][:3]

    def one(case):
        _, d = _draft(cfg, case)
        return approve(d, EDIT, approver="T", cfg=cfg, client=DynamicsClient(cfg, "x")).status
    with ThreadPoolExecutor(15) as ex:
        statuses = list(ex.map(one, cases))
    OutboxQueue(queue_path(cfg)).drain(DynamicsClient(cfg, "x"), wait=True, timeout_s=60)
    stored = {json.loads(p.read_text("utf-8"))["msdyn_name"] for p in (tmp_path / "srv").glob("*.json")}
    assert stored == {c.ticket["ticket_id"] for c in cases}
    assert mock.state.stats["throttled"] > 0 and set(statuses) <= {"geschrieben", "in_warteschlange"}
    blob = read_all(tmp_path)
    for c in cases:
        for s in c.secrets:
            assert s not in blob


def test_a_claimed_job_is_not_claimed_again(tmp_path):
    """Two workers: the second must not take a job the first is delivering (no double send)."""
    from techdoc.outbox_queue import OutboxQueue
    q = OutboxQueue(tmp_path / "q.sqlite3")
    jid = q.enqueue("T-1", {"msdyn_name": "T-1"}, "abc")
    assert q._claim(jid) is not None
    assert q._claim(jid) is None
    assert q.due() == []
