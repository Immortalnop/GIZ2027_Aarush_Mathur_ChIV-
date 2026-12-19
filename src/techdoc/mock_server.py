"""Mock Dynamics 365 Web API (FastAPI).

POST /api/data/v9.2/msdyn_workorders   create/update a work order (idempotent per ticket)
GET  /api/data/v9.2/msdyn_workorders   list stored work orders
GET  /api/data/v9.2/msdyn_workorders/{id}
GET  /health

Defence in depth: the server runs the secret check again and rejects a dirty
payload with 422, even if the client was bypassed.
Optional: set TECHDOC_MOCK_TOKEN to require "Authorization: Bearer <token>".
Run:  techdoc serve   (or: uvicorn techdoc.mock_server:app --port 8765)
"""
from __future__ import annotations

import json
import os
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


def create_app(outbox: str | Path | None = None) -> FastAPI:
    cfg = load_config()
    store = OutboxStore(outbox or resolve_path(cfg, "outbox"))
    app = FastAPI(title="Mock Dynamics 365 (TechDoc)", version="1.0")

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
