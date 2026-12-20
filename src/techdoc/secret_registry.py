"""Credential reuse across customers (item 12) and the secret-debt register (item 13).

Every credential that turns up in an approved report is recorded as a *keyed* fingerprint,
HMAC-SHA256 with a key from the environment (``TECHDOC_FINGERPRINT_KEY``, at least 32
characters; Azure Key Vault in production). The value itself is never stored, and without
the key a fingerprint cannot be tested against a password list. The customer is stored the
same way, so the register holds no names either.

Two things follow from it:

- **Reuse across customers**: when a draft contains a credential already seen at *another*
  customer, the technician is warned and a follow-up task asks to change it everywhere.
  One leaked admin password then does not open several customers.
- **Secret debt**: each credential seen in a note is an open item ("rotate this") until a
  team lead marks it rotated (``techdoc debt``). If a credential reported as rotated shows
  up again, the draft says so: it was not actually changed.

Without a key the feature is off and says so; there is deliberately no built-in default key.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .guardrail.normalize import normalize

KEY_ENV = "TECHDOC_FINGERPRINT_KEY"
MIN_KEY_LEN = 32
# a fingerprint of a whole described sentence or of decoded blobs says nothing about reuse
SKIP_TYPES = {"UMSCHRIEBEN", "KODIERT"}
_EDGE = "\"'„“”‚‘’»«`()[]{}<>.,;:!? \t\n"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sightings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fp TEXT NOT NULL,                 -- HMAC of the credential
    kunde_fp TEXT NOT NULL,           -- HMAC of the customer name
    ticket_id TEXT NOT NULL,
    typ TEXT NOT NULL,
    ts REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'offen' CHECK (status IN ('offen', 'rotiert')),
    resolved_ts REAL, resolved_by TEXT,
    UNIQUE (fp, ticket_id)
);
CREATE INDEX IF NOT EXISTS sightings_fp ON sightings (fp);
CREATE TABLE IF NOT EXISTS allowlist (          -- "not a secret" proposals, per customer (item 17)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kunde_fp TEXT NOT NULL,
    fp TEXT NOT NULL,
    shape TEXT NOT NULL,              -- character classes only ("AA-AA9AA9AA")
    kontext TEXT NOT NULL,            -- the redacted sentence around the placeholder
    ticket_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'vorgeschlagen' CHECK (status IN ('vorgeschlagen', 'erlaubt', 'abgelehnt')),
    proposed_by TEXT NOT NULL, proposed_ts REAL NOT NULL,
    decided_by TEXT, decided_ts REAL, grund TEXT,
    UNIQUE (kunde_fp, fp)
);
"""


def load_key() -> bytes | None:
    v = os.environ.get(KEY_ENV, "")
    return v.encode("utf-8") if len(v) >= MIN_KEY_LEN else None


def keyed_fp(key: bytes, value: str) -> str:
    v = normalize(value).strip(_EDGE)
    return hmac.new(key, v.encode("utf-8"), hashlib.sha256).hexdigest()


def kunde_fp(key: bytes, kunde: str) -> str:
    k = " ".join(normalize(kunde or "").lower().split())
    return hmac.new(key, b"kunde:" + k.encode("utf-8"), hashlib.sha256).hexdigest()


def registry_path(cfg: dict[str, Any]) -> Path:
    from .config import resolve_path
    return resolve_path(cfg, "audit_log").parent / "secrets_registry.sqlite3"


class SecretRegistry:
    def __init__(self, path: str | Path, key: bytes) -> None:
        self.path, self.key = Path(path), key

    @contextmanager
    def _db(self, create: bool = True) -> Iterator[sqlite3.Connection | None]:
        if not create and not self.path.exists():
            yield None                       # a draft only reads: never create files for it
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA secure_delete=ON")
            db.executescript(_SCHEMA)
            yield db
        finally:
            db.close()

    # ------------------------------------------------------------------ draft time (read only)
    def check(self, kunde: str, items: dict[str, tuple[str, str]]) -> list[dict[str, Any]]:
        """items: placeholder -> (typ, fp). Returns findings about reuse and failed rotations."""
        kf = kunde_fp(self.key, kunde) if kunde.strip() else ""
        out = []
        with self._db(create=False) as db:
            if db is None:
                return out
            for ph, (typ, fp) in items.items():
                others = db.execute("SELECT COUNT(DISTINCT kunde_fp) FROM sightings WHERE fp=? AND kunde_fp!=? "
                                    "AND kunde_fp!=''", (fp, kf)).fetchone()[0] if kf else 0
                rotated = db.execute("SELECT MAX(resolved_ts) FROM sightings WHERE fp=? AND kunde_fp=? AND status='rotiert'",
                                     (fp, kf)).fetchone()[0] if kf else None
                if others or rotated:
                    out.append({"platzhalter": ph, "typ": typ, "andere_kunden": others, "rotiert_gemeldet": rotated})
        return out

    # ------------------------------------------------------------------ approval time
    def record(self, kunde: str, ticket_id: str, items: dict[str, tuple[str, str]]) -> int:
        kf = kunde_fp(self.key, kunde) if kunde.strip() else ""
        now = time.time()
        n = 0
        with self._db() as db:
            for _ph, (typ, fp) in items.items():
                cur = db.execute("INSERT OR IGNORE INTO sightings (fp, kunde_fp, ticket_id, typ, ts) VALUES (?,?,?,?,?)",
                                 (fp, kf, ticket_id, typ, now))
                n += cur.rowcount
        return n

    # ------------------------------------------------------------------ register
    def debts(self, include_rotated: bool = False) -> list[dict[str, Any]]:
        """One row per credential and customer: first/last seen, tickets, reuse elsewhere."""
        where = "" if include_rotated else "WHERE s.status='offen'"
        q = f"""
            SELECT MIN(s.id) AS id, s.typ, s.status, MIN(s.ts) AS first_ts, MAX(s.ts) AS last_ts,
                   COUNT(*) AS sightings, GROUP_CONCAT(s.ticket_id, ', ') AS tickets, s.fp, s.kunde_fp,
                   (SELECT COUNT(DISTINCT o.kunde_fp) FROM sightings o
                     WHERE o.fp = s.fp AND o.kunde_fp != s.kunde_fp AND o.kunde_fp != '') AS andere_kunden
            FROM sightings s {where}
            GROUP BY s.fp, s.kunde_fp, s.status ORDER BY first_ts"""
        with self._db(create=False) as db:
            if db is None:
                return []
            rows = [dict(r) for r in db.execute(q)]
        now = time.time()
        for r in rows:
            r["alter_tage"] = int((now - r["first_ts"]) // 86400)
            r["kennung"] = r["fp"][:8]          # short id for people; never the value
            del r["fp"], r["kunde_fp"]
        return rows

    def resolve(self, debt_id: int, by: str) -> int:
        """Mark a credential at a customer as rotated (all its open sightings there)."""
        with self._db() as db:
            row = db.execute("SELECT fp, kunde_fp FROM sightings WHERE id=?", (debt_id,)).fetchone()
            if not row:
                return 0
            cur = db.execute("UPDATE sightings SET status='rotiert', resolved_ts=?, resolved_by=? "
                             "WHERE fp=? AND kunde_fp=? AND status='offen'", (time.time(), by, row["fp"], row["kunde_fp"]))
            return cur.rowcount

    def for_customer(self, kunde: str) -> dict[str, Any]:
        """Open rotation debts at one customer: counts and types only (for the visit briefing)."""
        out: dict[str, Any] = {"offen": 0, "typen": [], "wiederverwendet": 0}
        if not kunde.strip():
            return out
        kf = kunde_fp(self.key, kunde)
        with self._db(create=False) as db:
            if db is None:
                return out
            rows = db.execute("""SELECT s.typ, (SELECT COUNT(DISTINCT o.kunde_fp) FROM sightings o
                                   WHERE o.fp = s.fp AND o.kunde_fp != s.kunde_fp AND o.kunde_fp != '') AS andere
                                 FROM sightings s WHERE s.kunde_fp=? AND s.status='offen' GROUP BY s.fp""", (kf,)).fetchall()
        out["offen"] = len(rows)
        out["typen"] = sorted({r["typ"] for r in rows})
        out["wiederverwendet"] = sum(1 for r in rows if r["andere"])
        return out

    # ------------------------------------------------------------------ "not a secret" (item 17)
    def propose(self, kunde: str, fp: str, shape: str, kontext: str, ticket_id: str, by: str) -> tuple[int, str]:
        """Returns (id, status). A value already seen as a credential is refused at once."""
        kf = kunde_fp(self.key, kunde) if kunde.strip() else ""
        if not kf:
            raise ValueError("Ausnahmen gelten je Kunde: Ticket ohne Kunde")
        now = time.time()
        with self._db() as db:
            seen = db.execute("SELECT COUNT(*) FROM sightings WHERE fp=?", (fp,)).fetchone()[0]
            status, grund, dby = ("abgelehnt", "bereits als Zugangsdatum erfasst", "system") if seen else ("vorgeschlagen", None, None)
            db.execute("INSERT OR IGNORE INTO allowlist (kunde_fp, fp, shape, kontext, ticket_id, status, proposed_by, "
                       "proposed_ts, decided_by, decided_ts, grund) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (kf, fp, shape, kontext[:300], ticket_id, status, by, now, dby, now if dby else None, grund))
            row = db.execute("SELECT id, status FROM allowlist WHERE kunde_fp=? AND fp=?", (kf, fp)).fetchone()
        return int(row["id"]), row["status"]

    def proposals(self, status: str = "vorgeschlagen") -> list[dict[str, Any]]:
        with self._db(create=False) as db:
            if db is None:
                return []
            return [dict(r) for r in db.execute(
                "SELECT id, shape, kontext, ticket_id, status, proposed_by, proposed_ts, decided_by, grund "
                "FROM allowlist WHERE status=? ORDER BY id", (status,))]

    def decide(self, pid: int, allow: bool, by: str, grund: str = "") -> bool:
        """False if unknown or already decided. Four-eyes: the proposer cannot decide their own proposal."""
        with self._db() as db:
            row = db.execute("SELECT proposed_by FROM allowlist WHERE id=?", (pid,)).fetchone()
            if row is not None and row["proposed_by"] == by:
                raise PermissionError("Vier-Augen-Prinzip: eigener Vorschlag – eine andere Teamleitung muss entscheiden")
            cur = db.execute("UPDATE allowlist SET status=?, decided_by=?, decided_ts=?, grund=? "
                             "WHERE id=? AND status='vorgeschlagen'",
                             ("erlaubt" if allow else "abgelehnt", by, time.time(), grund or None, pid))
            return cur.rowcount == 1

    def allowed(self, kunde: str) -> frozenset[str]:
        if not (kunde or "").strip():
            return frozenset()
        with self._db(create=False) as db:
            if db is None:
                return frozenset()
            return frozenset(r[0] for r in db.execute("SELECT fp FROM allowlist WHERE kunde_fp=? AND status='erlaubt'",
                                                      (kunde_fp(self.key, kunde),)))

    def summary(self) -> dict[str, Any]:
        rows = self.debts()
        return {"offen": len(rows), "aelter_30_tage": sum(r["alter_tage"] > 30 for r in rows),
                "ueber_kunden_wiederverwendet": sum(r["andere_kunden"] > 0 for r in rows)}
