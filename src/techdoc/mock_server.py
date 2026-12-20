"""Mock Dynamics 365 Web API (FastAPI).

POST /api/data/v9.2/msdyn_workorders   create/update a work order (idempotent per ticket)
GET  /api/data/v9.2/msdyn_workorders   list stored work orders
GET  /api/data/v9.2/msdyn_workorders/{id}
GET  /health

Defence in depth: the server runs the secret check again and rejects a dirty
payload with 422, even if the client was bypassed.
Optional: set TECHDOC_MOCK_TOKEN to require "Authorization: Bearer <token>".
Optional: set TECHDOC_MOCK_LIMIT=N/S (e.g. 5/1) to imitate Dynamics service-protection
limits: more than N POSTs within S seconds get 429 with a Retry-After header.
Run:  techdoc serve   (or: uvicorn techdoc.mock_server:app --port 8765)
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from .config import load_config, resolve_path
from .dynamics import OutboxStore, WriteBlocked

MAX_BODY = 1_000_000
BASE = "/api/data/v9.2/msdyn_workorders"


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _parse_limit(spec: str | None) -> tuple[int, float] | None:
    if not spec:
        return None
    n, _, sec = spec.partition("/")
    try:
        return max(1, int(n)), max(0.1, float(sec or 1))
    except ValueError:
        return None


def create_app(outbox: str | Path | None = None, limit: str | None = None) -> FastAPI:
    cfg = load_config()
    store = OutboxStore(outbox or resolve_path(cfg, "outbox"))
    app = FastAPI(title="Mock Dynamics 365 (TechDoc)", version="1.0")
    rate = _parse_limit(limit if limit is not None else os.environ.get("TECHDOC_MOCK_LIMIT"))
    hits: deque[float] = deque()
    lock = threading.Lock()
    app.state.stats = {"accepted": 0, "throttled": 0}

    def _throttle() -> float:
        """Seconds to wait (0 = go ahead). Sliding window, like Dynamics' per-user limit."""
        if not rate:
            return 0.0
        n, window = rate
        now = time.monotonic()
        with lock:
            while hits and hits[0] <= now - window:
                hits.popleft()
            if len(hits) >= n:
                return hits[0] + window - now
            hits.append(now)
            return 0.0

    def _auth_ok(authorization: str | None) -> bool:
        token = os.environ.get("TECHDOC_MOCK_TOKEN")
        return not token or authorization == f"Bearer {token}"

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(BASE)
    async def create(request: Request, authorization: str | None = Header(default=None)) -> JSONResponse:
        if not _auth_ok(authorization):
            return _error(401, "Unauthorized", "Ungültiges oder fehlendes Token")
        wait = _throttle()
        if wait > 0:
            app.state.stats["throttled"] += 1
            return JSONResponse(status_code=429, headers={"Retry-After": str(max(1, math.ceil(wait)))},
                                content={"error": {"code": "0x80072322", "message":
                                         "Number of requests exceeded the limit (mock service protection)."}})
        body = await request.body()
        if len(body) > MAX_BODY:
            return _error(413, "PayloadTooLarge", "Payload größer als 1 MB")
        try:
            payload: Any = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error(400, "BadRequest", "Kein gültiges JSON")
        try:
            wid, path, status = store.save(payload)
        except WriteBlocked as exc:
            code = "SecretDetected" if "Geheimnis" in str(exc) or "Prüfung" in str(exc) else "ValidationFailed"
            return _error(422, code, str(exc))
        app.state.stats["accepted"] += 1
        return JSONResponse(status_code=201 if status == "geschrieben" else 200,
                            headers={"OData-EntityId": f"{BASE}({wid})"},
                            content={"msdyn_workorderid": wid, "status": status, "pfad": str(path)})

    @app.get(BASE)
    def list_orders() -> dict[str, Any]:
        items = []
        if store.dir.exists():
            for p in sorted(store.dir.glob("*.json")):
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    items.append({"msdyn_workorderid": d.get("msdyn_workorderid"), "msdyn_name": d.get("msdyn_name")})
                except (json.JSONDecodeError, OSError):
                    continue
        return {"value": items}

    @app.get(BASE + "/{wid}")
    def get_order(wid: str) -> JSONResponse:
        if store.dir.exists():
            for p in store.dir.glob("*.json"):
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
                if d.get("msdyn_workorderid") == wid:
                    return JSONResponse(d)
        return _error(404, "NotFound", "Arbeitsauftrag nicht gefunden")

    return app


app = create_app()
