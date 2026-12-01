"""Simulated downstream claims administration system (FICTIONAL).

Stands in for a carrier's claim system so the guarded integration can be exercised end to
end. It has its own SQLite database and exposes:

  GET  /api/v1/claims/{claim_number}            claim file lookup
  GET  /api/v1/claims?claimant=<name>           search by claimant name
  POST /api/v1/claims/{claim_number}/postings   post approved document data (Idempotency-Key required)
  GET  /api/v1/postings                         what has been posted (for the demo UI)
  POST /admin/faults                            inject failures: error_503 | timeout | lose_response

Idempotency: the first request with a key is stored with a hash of its body. A repeat with the
same key and body returns the original receipt (HTTP 200, idempotent_replay=true); the same key
with a different body is rejected with 409. `lose_response` commits the posting and then
returns 503, which is how a real system looks when the response is lost on the way back.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

SEED_CLAIMS = [
    {"claim_number": "WC-2026-004117", "claimant_name": "Dana R. Whitfield", "ssn_last4": "4321",
     "employer_name": "Granite Ridge Distribution LLC", "date_of_injury": "2026-03-14", "status": "open", "adjuster": "M. Castellano"},
    {"claim_number": "WC-2026-004188", "claimant_name": "Marisol Okafor", "ssn_last4": "4322",
     "employer_name": "Bayside Memorial Care Center", "date_of_injury": "2026-04-02", "status": "open", "adjuster": "M. Castellano"},
    {"claim_number": "WC-2026-004203", "claimant_name": "Tomas Lindqvist", "ssn_last4": "4323",
     "employer_name": "Cobalt Peak Roofing Co.", "date_of_injury": "2026-05-19", "status": "open", "adjuster": "J. Abernathy"},
    {"claim_number": "WC-2026-004251", "claimant_name": "Priya Raman", "ssn_last4": "4324",
     "employer_name": "Northfield Unified School District (fictional)", "date_of_injury": "2026-06-09", "status": "open",
     "adjuster": "J. Abernathy"},
    {"claim_number": "WC-2026-004299", "claimant_name": "Andre Batiste", "ssn_last4": "4325",
     "employer_name": "Swiftline Courier Services Inc.", "date_of_injury": "2026-07-22", "status": "open", "adjuster": "M. Castellano"},
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (claim_number TEXT PRIMARY KEY, record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS postings (
    transaction_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE, body_sha256 TEXT NOT NULL,
    claim_number TEXT NOT NULL, client_id TEXT NOT NULL, body TEXT NOT NULL, received_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS faults (id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT, remaining INTEGER NOT NULL DEFAULT 0);
"""


def create_app(db_path: Path | str, token: str, timeout_sleep_s: float = 6.0, seed_claims: list[dict] | None = None) -> FastAPI:
    lock = threading.Lock()
    conn = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for c in (seed_claims if seed_claims is not None else SEED_CLAIMS):
        conn.execute("INSERT OR IGNORE INTO claims VALUES (?, ?)", (c["claim_number"], json.dumps(c)))
    conn.execute("INSERT OR IGNORE INTO faults(id, mode, remaining) VALUES (1, NULL, 0)")

    app = FastAPI(title="Simulated Claims System (fictional)", docs_url="/docs", redoc_url=None)

    def auth(authorization: str | None) -> None:
        if authorization != f"Bearer {token}":
            raise HTTPException(401, "missing or invalid integration token")

    def take_fault() -> str | None:
        with lock:
            r = conn.execute("SELECT mode, remaining FROM faults WHERE id = 1").fetchone()
            if r["mode"] and r["remaining"] > 0:
                conn.execute("UPDATE faults SET remaining = remaining - 1 WHERE id = 1")
                return r["mode"]
        return None

    @app.get("/api/v1/claims/{claim_number}")
    def get_claim(claim_number: str, authorization: str | None = Header(None)):
        auth(authorization)
        r = conn.execute("SELECT record FROM claims WHERE claim_number = ?", (claim_number,)).fetchone()
        if not r:
            raise HTTPException(404, "claim not found")
        return json.loads(r["record"])

    @app.get("/api/v1/claims")
    def find_claims(claimant: str = "", authorization: str | None = Header(None)):
        auth(authorization)
        words = {w for w in claimant.lower().split() if len(w) > 1}
        out = []
        for r in conn.execute("SELECT record FROM claims"):
            rec = json.loads(r["record"])
            if words and len(words & set(rec["claimant_name"].lower().replace(".", "").split())) >= min(2, len(words)):
                out.append(rec)
        return out

    @app.post("/api/v1/claims/{claim_number}/postings")
    async def post(claim_number: str, request: Request, authorization: str | None = Header(None),
                   idempotency_key: str | None = Header(None), x_client_id: str | None = Header(None)):
        auth(authorization)
        if not idempotency_key or len(idempotency_key) < 16:
            raise HTTPException(400, "Idempotency-Key header is required")
        raw = await request.body()
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as e:
            raise HTTPException(400, "body must be JSON") from e
        if not conn.execute("SELECT 1 FROM claims WHERE claim_number = ?", (claim_number,)).fetchone():
            raise HTTPException(404, "claim not found")
        fault = take_fault()
        if fault == "error_503":
            return JSONResponse({"detail": "service unavailable (injected)"}, status_code=503)
        body_hash = hashlib.sha256(raw).hexdigest()
        with lock:
            existing = conn.execute("SELECT * FROM postings WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
            if existing:
                if existing["body_sha256"] != body_hash:
                    return JSONResponse({"detail": "Idempotency-Key reused with a different body"}, status_code=409)
                return JSONResponse({"transaction_id": existing["transaction_id"], "status": "posted",
                                     "received_at": existing["received_at"], "idempotent_replay": True}, status_code=200)
            tx = "TX-" + secrets.token_hex(5).upper()
            received = datetime.now(UTC).isoformat(timespec="seconds")
            conn.execute("INSERT INTO postings VALUES (?,?,?,?,?,?,?)",
                         (tx, idempotency_key, body_hash, claim_number, x_client_id or "", json.dumps(body), received))
        if fault == "lose_response":
            return JSONResponse({"detail": "gateway timeout (injected after commit)"}, status_code=503)
        if fault == "timeout":
            await asyncio.sleep(timeout_sleep_s)  # committed, but the client gives up before the reply arrives
        return JSONResponse({"transaction_id": tx, "status": "posted", "received_at": received,
                             "idempotent_replay": False}, status_code=201)

    @app.get("/api/v1/postings")
    def postings(authorization: str | None = Header(None)):
        auth(authorization)
        rows = conn.execute("SELECT transaction_id, idempotency_key, claim_number, received_at, body FROM postings "
                            "ORDER BY received_at DESC").fetchall()
        return [dict(r) | {"body": json.loads(r["body"])} for r in rows]

    @app.post("/admin/faults")
    def set_fault(spec: dict, authorization: str | None = Header(None)):
        auth(authorization)
        mode = spec.get("mode")
        if mode not in (None, "error_503", "timeout", "lose_response"):
            raise HTTPException(400, "mode must be error_503, timeout, lose_response or null")
        count = int(spec.get("count", 1)) if mode else 0
        with lock:
            conn.execute("UPDATE faults SET mode = ?, remaining = ? WHERE id = 1", (mode, max(0, min(count, 10))))
        return {"mode": mode, "remaining": count}

    @app.get("/admin/faults")
    def get_fault(authorization: str | None = Header(None)):
        auth(authorization)
        r = conn.execute("SELECT mode, remaining FROM faults WHERE id = 1").fetchone()
        return {"mode": r["mode"], "remaining": r["remaining"]}

    app.state.conn = conn
    return app
