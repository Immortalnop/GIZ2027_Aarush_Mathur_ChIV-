"""Deletion plan, enforced (item 11; see docs/compliance/loeschkonzept.md).

``techdoc purge`` deletes what the app keeps locally once its period is over:

- audit log lines (metadata only)             retention.audit_days        default 365
- send queue: delivered jobs (metadata only)  retention.queue_sent_days   default 90
- send queue: failed jobs (still hold a payload, so they are not kept forever)
                                              retention.queue_failed_days default 30
- outbox/history: superseded report versions  retention.history_days      default 30
- secret register: rotated entries            retention.registry_rotated_days default 365
  (open entries stay until a team lead marks them rotated: that is the point of the register)

The outbox itself stands in for Dynamics 365, the system of record: its retention follows
the customer's records policy there (commercial/tax periods), not this app.
Raw technician notes are never stored, so there is nothing to delete for them.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime
from typing import Any

from .config import resolve_path
from .outbox_queue import queue_path
from .secret_registry import registry_path

DEFAULTS = {"audit_days": 365, "queue_sent_days": 90, "queue_failed_days": 30, "history_days": 30,
            "registry_rotated_days": 365}


def _days(cfg: dict[str, Any], key: str) -> float:
    v = (cfg.get("retention") or {}).get(key, DEFAULTS[key])
    return float(v)


def purge(cfg: dict[str, Any], *, dry_run: bool = False, now: float | None = None) -> dict[str, int]:
    now = time.time() if now is None else now
    out = {"audit_lines": 0, "queue_sent": 0, "queue_failed": 0, "history_files": 0, "registry_rotated": 0}

    # audit log: rewrite without the old lines (atomic replace)
    audit = resolve_path(cfg, "audit_log")
    cutoff = now - _days(cfg, "audit_days") * 86400
    for _attempt in range(5):                     # an approval appending meanwhile must not be lost
        if not audit.exists():
            break
        raw = audit.read_bytes()
        keep, old = [], 0
        for line in raw.decode("utf-8").splitlines():
            try:
                ts = datetime.fromisoformat(json.loads(line)["ts"]).timestamp()
            except (ValueError, KeyError, TypeError):
                keep.append(line)                 # unreadable lines are kept, not silently lost
                continue
            if ts < cutoff:
                old += 1
            else:
                keep.append(line)
        out["audit_lines"] = old
        if not old or dry_run:
            break
        tmp = audit.with_suffix(".jsonl.tmp")
        tmp.write_text("".join(f"{x}\n" for x in keep), "utf-8")
        if audit.stat().st_size != len(raw):      # grew while we filtered: start again
            tmp.unlink()
            continue
        os.replace(tmp, audit)
        break

    # send queue
    qp = queue_path(cfg)
    if qp.exists():
        db = sqlite3.connect(qp, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA secure_delete=ON")
            for status, key, name in (("sent", "queue_sent_days", "queue_sent"), ("failed", "queue_failed_days", "queue_failed")):
                lim = now - _days(cfg, key) * 86400
                n = db.execute("SELECT COUNT(*) FROM jobs WHERE status=? AND updated<?", (status, lim)).fetchone()[0]
                out[name] = n
                if n and not dry_run:
                    db.execute("DELETE FROM jobs WHERE status=? AND updated<?", (status, lim))
            if not dry_run and (out["queue_sent"] or out["queue_failed"]):
                db.execute("VACUUM")              # freed pages are rewritten, not left in the file
        finally:
            db.close()

    # secret register: rotated entries
    rp = registry_path(cfg)
    if rp.exists():
        db = sqlite3.connect(rp, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA secure_delete=ON")
            lim = now - _days(cfg, "registry_rotated_days") * 86400
            n = db.execute("SELECT COUNT(*) FROM sightings WHERE status='rotiert' AND resolved_ts<?", (lim,)).fetchone()[0]
            out["registry_rotated"] = n
            if n and not dry_run:
                db.execute("DELETE FROM sightings WHERE status='rotiert' AND resolved_ts<?", (lim,))
                db.execute("VACUUM")
        finally:
            db.close()

    # superseded versions in the (mock) outbox
    hist = resolve_path(cfg, "outbox") / "history"
    lim = now - _days(cfg, "history_days") * 86400
    if hist.is_dir():
        for p in hist.glob("*.json"):
            if p.stat().st_mtime < lim:
                out["history_files"] += 1
                if not dry_run:
                    p.unlink()
    return out
