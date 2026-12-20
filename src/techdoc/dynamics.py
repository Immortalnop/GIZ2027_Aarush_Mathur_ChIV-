"""Mock Dynamics 365 write-back.

The payload is *modelled after* a Dynamics 365 Field Service work order
(msdyn_workorder) with follow-up tasks; it is not the exact production schema.
Writes go to the mock HTTP server if it is running, otherwise straight to
``outbox/`` (same storage code, same server-side secret check).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from . import egress
from .guardrail import SecretLeakError
from .models import SECTION_LABELS, SECTIONS, Bericht

_NAMESPACE = uuid.UUID("6f1c3b5e-2a0d-4c71-9d39-6b7d1b7c0a11")
_LOCK = threading.Lock()
REQUIRED_KEYS = ("msdyn_name", "msdyn_workordersummary", "techdoc_bericht", "techdoc_meta")


class WriteBlocked(Exception):
    """The write was refused. ``reasons`` are German, user-facing, and never contain secret values."""

    def __init__(self, reasons: list[str] | str) -> None:
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


class TransientError(WriteBlocked):
    """Not delivered *yet*: throttled (429), server error (5xx) or unreachable. Worth retrying."""

    def __init__(self, reasons: list[str] | str, retry_after: float = 0.0) -> None:
        super().__init__(reasons)
        self.retry_after = max(0.0, float(retry_after))


def _retry_after(r: httpx.Response, fallback: float) -> float:
    """Retry-After in seconds (Dynamics sends seconds; an HTTP date is treated as the fallback)."""
    try:
        return max(0.0, float(r.headers.get("Retry-After", "")))
    except ValueError:
        return fallback


def safe_id(ticket_id: str) -> str:
    """File-system safe id (blocks path traversal like '../../etc/passwd')."""
    s = re.sub(r"[^A-Za-z0-9_\-]", "_", ticket_id or "").strip("._-")
    return s[:64] or "ohne_id"


def workorder_id(ticket_id: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, ticket_id))


def summary_text(b: Bericht) -> str:
    lines = []
    for sec in SECTIONS:
        items = b.section(sec)
        lines.append(f"{SECTION_LABELS[sec]}:")
        lines += [f"- {e.text}" for e in items] or ["- keine"]
    return "\n".join(lines)


def build_payload(b: Bericht, *, approver: str, adapter: str, redaction_count: int, edit_rate: float,
                  approved_at: str | None = None,
                  nicht_zugeordnet: list[dict[str, str]] | None = None,
                  abrechnung: dict[str, Any] | None = None) -> dict[str, Any]:
    approved_at = approved_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    wid = workorder_id(b.ticket_id)
    return {
        "msdyn_workorderid": wid,
        "msdyn_name": b.ticket_id,
        "msdyn_serviceaccount_name": b.kunde,
        "msdyn_primaryresource_name": b.techniker,
        "msdyn_systemstatus": 690970004,          # "Completed" in Field Service option-set terms (mock)
        "msdyn_workordersummary": summary_text(b),
        "techdoc_bericht": {
            sec: [{"text": e.text, "quelle": e.quelle, "herkunft": e.herkunft.value} for e in b.section(sec)]
            for sec in SECTIONS
        },
        # production: minutes -> a Field Service time entry (msdyn_timeentry); extra work -> a new work order
        "techdoc_abrechnung": abrechnung or {"arbeitszeit_minuten": None, "zusatzleistungen": []},
        "tasks": [
            {"subject": e.text[:200], "description": e.text, "regardingobjectid_msdyn_workorder": wid,
             "techdoc_herkunft": e.herkunft.value}
            for e in b.folgeaufgaben
        ],
        "techdoc_meta": {
            "approved_by": approver,
            "approved_at": approved_at,
            "adapter": adapter,
            "secrets_redacted": redaction_count,
            "edit_rate": round(edit_rate, 3),
            "schema": "modelled after msdyn_workorder (mock)",
        },
        # lines under a section name the system could not identify: kept and flagged for review.
        # Top level (not in techdoc_meta) so a change here counts as a content change.
        "techdoc_nicht_zugeordnet": list(nicht_zugeordnet or []),
    }


def validate_payload(payload: Any) -> list[str]:
    errs = []
    if not isinstance(payload, dict):
        return ["Payload ist kein JSON-Objekt"]
    for k in REQUIRED_KEYS:
        if k not in payload:
            errs.append(f"Pflichtfeld fehlt: {k}")
    if not str(payload.get("msdyn_name", "")).strip():
        errs.append("msdyn_name (Ticket-ID) ist leer")
    rep = payload.get("techdoc_bericht")
    if isinstance(rep, dict):
        for sec in SECTIONS:
            if not isinstance(rep.get(sec, []), list):
                errs.append(f"techdoc_bericht.{sec} muss eine Liste sein")
    return errs


def content_hash(payload: dict[str, Any]) -> str:
    stable = {k: v for k, v in payload.items() if k != "techdoc_meta"}
    return hashlib.sha256(json.dumps(stable, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class OutboxStore:
    """Idempotent storage: same content -> 'unveraendert'; new content -> previous version moved to history/."""

    def __init__(self, directory: str | Path) -> None:
        self.dir = Path(directory)

    def save(self, payload: dict[str, Any]) -> tuple[str, Path, str]:
        errs = validate_payload(payload)
        if errs:
            raise WriteBlocked(errs)
        try:
            egress.check("dynamics-datei", payload)
        except SecretLeakError as exc:
            raise WriteBlocked(f"Serverseitige Prüfung: {exc}") from None
        sid = safe_id(str(payload["msdyn_name"]))
        wid = payload.get("msdyn_workorderid") or workorder_id(str(payload["msdyn_name"]))
        h = content_hash(payload)
        with _LOCK:
            self.dir.mkdir(parents=True, exist_ok=True)
            path = self.dir / f"{sid}.json"
            status = "geschrieben"
            if path.exists():
                try:
                    old = json.loads(path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    old = {}
                if content_hash(old) == h:
                    return wid, path, "unveraendert"
                hist = self.dir / "history"
                hist.mkdir(exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                path.replace(hist / f"{sid}__{stamp}.json")
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)  # atomic on POSIX
        return wid, path, status


class DynamicsClient:
    """Sends one payload. Waits out short throttling (429 + Retry-After) in place; longer
    waits are left to the send queue (outbox_queue.py), which retries later."""

    def __init__(self, cfg: dict[str, Any], outbox: str | Path) -> None:
        d = cfg.get("dynamics", {})
        self.mode = d.get("mode", "auto")
        self.url = d.get("url", "")
        self.timeout = float(d.get("timeout_s", 3))
        self.max_retries = int(d.get("max_retries", 3))
        self.max_inline_wait = float(d.get("max_inline_wait_s", 5))
        self.store = OutboxStore(outbox)
        self.sleep = time.sleep
        self.throttled = 0           # 429 answers seen by this client (load test reads it)
        try:
            from .config import resolve_path
            self.audit: Any = resolve_path(cfg, "audit_log")
        except (KeyError, TypeError, ValueError):
            self.audit = None

    def _post_once(self, payload: dict[str, Any]) -> tuple[str, str, str, str] | None:
        try:
            egress.check("dynamics-http", payload, audit=self.audit)
        except SecretLeakError as exc:
            raise WriteBlocked(str(exc)) from None
        try:
            r = httpx.post(self.url, json=payload, timeout=self.timeout)
        except (httpx.ConnectError, httpx.TimeoutException):
            if self.mode == "http":
                raise TransientError("Mock-Dynamics-Server nicht erreichbar", retry_after=5) from None
            return None                                   # auto: fall back to file
        if r.status_code in (200, 201):
            body = r.json()
            return body.get("msdyn_workorderid", ""), "http", body.get("pfad", ""), body.get("status", "geschrieben")
        if r.status_code == 429 or r.status_code >= 500:
            if r.status_code == 429:
                self.throttled += 1
            raise TransientError(f"Dynamics ausgelastet (HTTP {r.status_code}), erneuter Versuch folgt",
                                 retry_after=_retry_after(r, 2.0))
        try:
            msg = r.json().get("error", {}).get("message", r.text[:200])
        except ValueError:
            msg = r.text[:200]
        raise WriteBlocked(f"Dynamics hat abgelehnt (HTTP {r.status_code}): {msg}")

    def send(self, payload: dict[str, Any]) -> tuple[str, str, str, str]:
        """Return (workorder_id, target, path, status). Raises TransientError if still not delivered."""
        if self.mode in ("auto", "http") and self.url:
            waited = 0.0
            for attempt in range(self.max_retries + 1):
                try:
                    res = self._post_once(payload)
                except TransientError as exc:
                    if attempt == self.max_retries or waited + exc.retry_after > self.max_inline_wait:
                        raise
                    self.sleep(exc.retry_after)
                    waited += exc.retry_after
                    continue
                if res is not None:
                    return res
                break
        wid, path, status = self.store.save(payload)
        return wid, "file", str(path), status


def append_audit(path: str | Path, entry: dict[str, Any]) -> None:
    """Append one line. The entry passes the egress gate first (types and counts only, never values)."""
    try:
        egress.check("audit", entry)
    except SecretLeakError as exc:
        raise WriteBlocked(f"Audit-Eintrag gesperrt: {exc}") from None
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
