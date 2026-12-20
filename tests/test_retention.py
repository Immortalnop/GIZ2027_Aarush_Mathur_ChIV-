"""Deletion plan (item 11): techdoc purge removes exactly what is past its period."""
from __future__ import annotations

import json
import os
import sqlite3
import time

from techdoc.outbox_queue import OutboxQueue, queue_path
from techdoc.retention import purge


def test_purge(cfg, tmp_path):
    now = time.time()
    audit = tmp_path / "logs" / "audit.jsonl"
    audit.parent.mkdir(parents=True)
    old = {"ts": "2020-01-01T00:00:00+00:00", "ticket_id": "T-old"}
    new = {"ts": "2099-01-01T00:00:00+00:00", "ticket_id": "T-new"}
    audit.write_text("\n".join([json.dumps(old), "kaputt", json.dumps(new)]) + "\n", "utf-8")

    q = OutboxQueue(queue_path(cfg))
    sent = q.enqueue("T-1", {"x": 1}, "a")
    q._set(sent, status="sent", payload=None)
    failed = q.enqueue("T-2", {"x": 2}, "b")
    q._set(failed, status="failed")
    pending = q.enqueue("T-3", {"x": 3}, "c")
    db = sqlite3.connect(queue_path(cfg))
    db.execute("UPDATE jobs SET updated=?", (now - 200 * 86400,))
    db.commit()
    db.close()

    hist = tmp_path / "outbox" / "history"
    hist.mkdir(parents=True)
    (hist / "old.json").write_text("{}")
    os.utime(hist / "old.json", (now - 40 * 86400,) * 2)
    (hist / "new.json").write_text("{}")

    assert purge(cfg, dry_run=True) == {"audit_lines": 1, "queue_sent": 1, "queue_failed": 1, "history_files": 1, "registry_rotated": 0}
    assert "T-old" in audit.read_text("utf-8")                    # dry run changed nothing
    purge(cfg)
    text = audit.read_text("utf-8")
    assert "T-old" not in text and "T-new" in text and "kaputt" in text
    assert [j["id"] for j in q.jobs()] == [pending]               # pending is never purged
    assert not (hist / "old.json").exists() and (hist / "new.json").exists()
    assert purge(cfg) == {"audit_lines": 0, "queue_sent": 0, "queue_failed": 0, "history_files": 0, "registry_rotated": 0}


def test_purge_keeps_a_line_appended_while_it_runs(cfg, tmp_path, monkeypatch):
    """An approval writing to the audit log during the purge must not be lost."""
    import pathlib
    audit = tmp_path / "logs" / "audit.jsonl"
    audit.parent.mkdir(parents=True, exist_ok=True)
    audit.write_text(json.dumps({"ts": "2020-01-01T00:00:00+00:00", "ticket_id": "T-old"}) + "\n", "utf-8")
    real_write = pathlib.Path.write_text
    appended = []

    def write_and_append(self, *a, **k):          # the tmp file is written: now an approval appends
        n = real_write(self, *a, **k)
        if self.name.endswith(".tmp") and not appended:
            with audit.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": "2099-01-01T00:00:00+00:00", "ticket_id": "T-during"}) + "\n")
            appended.append(1)
        return n

    monkeypatch.setattr(pathlib.Path, "write_text", write_and_append)
    purge(cfg)
    text = audit.read_text("utf-8")
    assert "T-during" in text and "T-old" not in text


import pytest  # noqa: E402


@pytest.mark.parametrize("val", ["-1", "0", "abc", "true", "nan"])
def test_bad_retention_period_is_refused(tmp_path, val):
    from techdoc.config import ConfigError, load_config
    p = tmp_path / "c.yaml"
    p.write_text(f"retention:\n  audit_days: {val}\n", "utf-8")
    with pytest.raises(ConfigError, match="retention.audit_days"):
        load_config(p)
