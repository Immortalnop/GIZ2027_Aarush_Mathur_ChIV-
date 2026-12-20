"""Send queue for approved reports (item 9): a transactional outbox in SQLite.

Every approved payload (already checked: it passed the final secret gate) is first
stored here, then delivered. If Dynamics throttles (429 + Retry-After), answers 5xx or
is unreachable, the job stays ``pending`` with a back-off and a worker delivers it later
(``techdoc queue run``). A rejection (4xx, e.g. 422 from the server-side secret check)
moves the job to ``failed`` with the reason, where it waits for a person
(``techdoc queue retry ID``). Nothing is lost and nothing is sent twice: the Dynamics
side is idempotent per ticket and content hash.

Data minimisation: the payload is deleted from the queue as soon as it is delivered;
only metadata (ticket id, hash, timestamps, attempts) remains.

Production (designed): the same pattern with Azure Service Bus or a Storage queue and an
Azure Function as the worker; Dynamics' service-protection limits (6,000 requests per
5 minutes per user, 429 with Retry-After) are honoured exactly like here.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .dynamics import DynamicsClient, TransientError, WriteBlocked

BACKOFF_BASE_S = 2.0
BACKOFF_MAX_S = 300.0
MAX_ATTEMPTS = 8

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    payload TEXT,                       -- NULL once delivered
    status TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL,
    last_error TEXT,
    workorder_id TEXT, target TEXT, path TEXT, result TEXT,
    created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs (status, next_try);
"""


def queue_path(cfg: dict[str, Any]) -> Path:
    """paths.queue_db, else queue.sqlite3 next to the audit log."""
    from .config import resolve_path
    p = (cfg.get("paths") or {}).get("queue_db")
    if p:
        return resolve_path(cfg, "queue_db")
    return resolve_path(cfg, "audit_log").parent / "queue.sqlite3"


class OutboxQueue:
    def __init__(self, path: str | Path, max_attempts: int = MAX_ATTEMPTS) -> None:
        self.path = Path(path)
        self.max_attempts = max_attempts
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        # one connection per operation: safe across threads; WAL lets readers and the writer overlap
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA secure_delete=ON")      # a delivered payload is overwritten, not just unlinked
            db.execute("PRAGMA busy_timeout=30000")
            yield db
        finally:
            db.close()

    # ------------------------------------------------------------------ writes
    def enqueue(self, ticket_id: str, payload: dict[str, Any], sha: str) -> int:
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM jobs WHERE ticket_id=? AND payload_sha256=? AND status='pending'",
                             (ticket_id, sha)).fetchone()
            if row:                       # the same approval again: one job, not two
                db.execute("COMMIT")
                return int(row["id"])
            cur = db.execute("INSERT INTO jobs (ticket_id, payload_sha256, payload, status, next_try, created, updated) "
                             "VALUES (?, ?, ?, 'pending', ?, ?, ?)",
                             (ticket_id, sha, json.dumps(payload, ensure_ascii=False), now, now, now))
            db.execute("COMMIT")
            return int(cur.lastrowid)

    def _claim(self, job_id: int) -> dict[str, Any] | None:
        """Take a due pending job (sets next_try ahead so a second worker skips it)."""
        now = time.time()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            # due only: a job another worker has just claimed (next_try pushed ahead) is skipped, not sent twice
            row = db.execute("SELECT * FROM jobs WHERE id=? AND status='pending' AND next_try<=?",
                             (job_id, now)).fetchone()
            if not row:
                db.execute("COMMIT")
                return None
            db.execute("UPDATE jobs SET attempts=attempts+1, next_try=?, updated=? WHERE id=?", (now + 60, now, job_id))
            db.execute("COMMIT")
            return dict(row) | {"attempts": row["attempts"] + 1}

    def _set(self, job_id: int, **fields: Any) -> None:
        fields["updated"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._db() as db:
            db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))

    def backoff(self, attempts: int, retry_after: float) -> float:
        return min(BACKOFF_MAX_S, max(retry_after, BACKOFF_BASE_S * 2 ** max(0, attempts - 1)))

    def deliver(self, job_id: int, client: DynamicsClient) -> dict[str, Any]:
        """Try one job now. Returns the job state; raises WriteBlocked only for a permanent rejection."""
        job = self._claim(job_id)
        if job is None:
            return self.get(job_id)
        try:
            wid, target, path, status = client.send(json.loads(job["payload"]))
        except TransientError as exc:
            if job["attempts"] >= self.max_attempts:
                self._set(job_id, status="failed", last_error=f"nach {job['attempts']} Versuchen: {exc}")
            else:
                self._set(job_id, next_try=time.time() + self.backoff(job["attempts"], exc.retry_after),
                          last_error=str(exc))
            return self.get(job_id) | {"retry_after": exc.retry_after}
        except WriteBlocked as exc:
            self._set(job_id, status="failed", last_error=str(exc))
            raise
        self._set(job_id, status="sent", payload=None, workorder_id=wid, target=target, path=path,
                  result=status, last_error=None)
        return self.get(job_id)

    def retry(self, job_id: int) -> bool:
        """A person sends a failed job back to the queue (payload still there: it was never delivered)."""
        with self._db() as db:
            cur = db.execute("UPDATE jobs SET status='pending', attempts=0, next_try=?, updated=? "
                             "WHERE id=? AND status='failed' AND payload IS NOT NULL", (time.time(), time.time(), job_id))
            return cur.rowcount == 1

    def drain(self, client: DynamicsClient, *, wait: bool = False, timeout_s: float = 120,
              on_sent: Any = None) -> dict[str, int]:
        """Deliver every due job; with wait=True keep going (sleeping until the next due time) until none is pending."""
        end = time.time() + timeout_s
        sent = failed = 0
        while True:
            for jid in self.due():
                try:
                    st = self.deliver(jid, client)
                except WriteBlocked:
                    failed += 1
                    continue
                if st["status"] == "sent":
                    sent += 1
                    if on_sent:
                        on_sent(st)
                elif st["status"] == "failed":
                    failed += 1
            nxt = self.next_due()
            if not wait or nxt is None or time.time() >= end:
                break
            time.sleep(min(max(0.0, nxt - time.time()), max(0.0, end - time.time())) + 0.01)
        return {"sent": sent, "failed": failed, **self.stats()}

    # ------------------------------------------------------------------ reads
    def get(self, job_id: int) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(row) if row else {}

    def due(self) -> list[int]:
        with self._db() as db:
            return [r[0] for r in db.execute("SELECT id FROM jobs WHERE status='pending' AND next_try<=? ORDER BY id",
                                             (time.time(),))]

    def next_due(self) -> float | None:
        with self._db() as db:
            r = db.execute("SELECT MIN(next_try) FROM jobs WHERE status='pending'").fetchone()
        return r[0]

    def stats(self) -> dict[str, int]:
        out = {"pending": 0, "sent_total": 0, "failed_total": 0}
        with self._db() as db:
            for status, n in db.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status"):
                out[{"pending": "pending", "sent": "sent_total", "failed": "failed_total"}[status]] = n
        return out

    def jobs(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        q = "SELECT id, ticket_id, status, attempts, next_try, last_error, target, result, created, updated FROM jobs"
        args: tuple = ()
        if status:
            q += " WHERE status=?"
            args = (status,)
        with self._db() as db:
            return [dict(r) for r in db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit))]
