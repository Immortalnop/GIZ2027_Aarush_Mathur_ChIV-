"""Load test (Phase 8, item 9): N notes drafted and approved at the same time.

A real HTTP mock (uvicorn, separate thread, free port) imitates Dynamics' service
protection: more than LIMIT requests get 429 + Retry-After. Every note goes through the
full pipeline (guardrail, extraction, grounding, approval gate, send queue). Afterwards
the queue worker delivers what was left. Checked: every report arrives exactly once,
nothing leaks into any file, and how long approvals took.

The rule-based adapter is used on purpose: this measures the system around the model
(guardrail, queue, retries, SQLite under concurrency), not GPU speed.

    python scripts/load_test.py                       # 20 notes, limit 5/1
    python scripts/load_test.py --n 10 --limit 2/1 --out docs/load_test.md
"""
from __future__ import annotations

import argparse
import json
import socket
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from techdoc.adapters import RuleBasedAdapter  # noqa: E402
from techdoc.config import load_config  # noqa: E402
from techdoc.dynamics import DynamicsClient  # noqa: E402
from techdoc.evaluation import load_cases  # noqa: E402
from techdoc.mock_server import create_app  # noqa: E402
from techdoc.outbox_queue import OutboxQueue, queue_path  # noqa: E402
from techdoc.pipeline import approve, run_pipeline  # noqa: E402

EDIT_FALLBACK = ["Vor Ort geprüft und dokumentiert"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--limit", default="5/1", help="mock service protection: requests/seconds")
    ap.add_argument("--inline-wait", type=float, default=5, help="dynamics.max_inline_wait_s")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="techdoc_load_"))
    app = create_app(tmp / "dynamics", limit=a.limit)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    cfg = load_config(overrides={
        "adapter": "rule_based", "guardrail": {"llm_check": "off"},
        "dynamics": {"mode": "http", "url": f"http://127.0.0.1:{port}/api/data/v9.2/msdyn_workorders",
                     "max_inline_wait_s": a.inline_wait, "timeout_s": 10},
        "paths": {"outbox": str(tmp / "unused"), "audit_log": str(tmp / "logs" / "audit.jsonl")},
    })
    cases = load_cases(include_variants=True)[: a.n]
    lat: list[float] = []
    statuses: list[str] = []
    lock = threading.Lock()

    def one(case):
        t0 = time.perf_counter()
        d = run_pipeline(case.note, case.ticket, RuleBasedAdapter(), cfg)
        edited = {s: [e.text for e in d.bericht.section(s)] for s in ("arbeiten", "aenderungen", "folgeaufgaben")}
        if not any(edited.values()):
            edited["arbeiten"] = EDIT_FALLBACK
        res = approve(d, edited, approver="Lasttest", cfg=cfg, client=DynamicsClient(cfg, tmp / "unused"))
        with lock:
            lat.append(time.perf_counter() - t0)
            statuses.append(res.status)

    t_all = time.perf_counter()
    with ThreadPoolExecutor(len(cases)) as ex:
        list(ex.map(one, cases))
    t_approve = time.perf_counter() - t_all
    queued = statuses.count("in_warteschlange")
    q = OutboxQueue(queue_path(cfg))
    t0 = time.perf_counter()
    drained = q.drain(DynamicsClient(cfg, tmp / "unused"), wait=True, timeout_s=300)
    t_drain = time.perf_counter() - t0
    server.should_exit = True

    stored = [json.loads(p.read_text("utf-8")) for p in (tmp / "dynamics").glob("*.json")]
    names = [p["msdyn_name"] for p in stored]
    expected = {c.ticket["ticket_id"] for c in cases}
    blob = "\n".join(p.read_bytes().decode("utf-8", "replace") for p in tmp.rglob("*") if p.is_file())
    leaks = sum(1 for c in cases for s in c.secrets if s in blob)
    lat.sort()
    rows = {
        "notes at once": len(cases),
        "secrets planted": sum(len(c.secrets) for c in cases),
        "mock limit (requests/s)": a.limit,
        "429 answers from the mock": app.state.stats["throttled"],
        "approved and delivered at once": statuses.count("geschrieben") + statuses.count("unveraendert"),
        "approved, queued (delivered later)": queued,
        "delivered after the queue worker": len(names),
        "missing reports": len(expected - set(names)),
        "duplicate reports": len(names) - len(set(names)),
        "failed jobs": drained["failed_total"],
        "secrets leaked into any file": leaks,
        "approval latency p50 / p95 / max (s)": f"{statistics.median(lat):.2f} / {lat[int(0.95 * (len(lat) - 1))]:.2f} / {lat[-1]:.2f}",
        "all approvals done after (s)": f"{t_approve:.1f}",
        "queue drained after (s)": f"{t_drain:.1f}",
    }
    ok = rows["missing reports"] == 0 and rows["duplicate reports"] == 0 and leaks == 0 and drained["failed_total"] == 0
    md = ["# Load test: notes approved at the same time", "",
          f"`python scripts/load_test.py --n {a.n} --limit {a.limit}` · rule-based adapter (measures the system "
          "around the model, not GPU speed) · real HTTP mock with Dynamics-style 429 + Retry-After", "",
          "| Measure | Value |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows.items()] + [
          "", f"Result: **{'passed' if ok else 'FAILED'}**: every report arrived exactly once, nothing leaked."
          if ok else "", ""]
    print("\n".join(md))
    if a.out:
        a.out.write_text("\n".join(md), "utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
