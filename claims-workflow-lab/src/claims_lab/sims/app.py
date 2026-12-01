"""SIMULATED external systems, run as a separate local process.

  * /sim/policy/v1          - a pretend employer/policy lookup API
  * /sim/claims-system/v1   - a pretend downstream claims system that receives FNOLs
  * /sim/control            - fault injection for the demo and the tests

Nothing here represents a real carrier, vendor or product API. All records
are fictional. It exists so the main app has something to call over real HTTP,
with real timeouts and real lost responses.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

# Fictional employers. Any resemblance to real organisations is unintended.
POLICIES = [
    {"policyNumber": "WC-SIM-10021", "employerName": "Harborview Logistics", "state": "FL",
     "effectiveFrom": "2026-01-01", "effectiveTo": "2026-12-31", "recordStatus": "on_file"},
    {"policyNumber": "WC-SIM-10057", "employerName": "Pinecrest Bakery Supply", "state": "FL",
     "effectiveFrom": "2026-03-01", "effectiveTo": "2027-02-28", "recordStatus": "on_file"},
    {"policyNumber": "WC-SIM-10102", "employerName": "Lakeside Assisted Living", "state": "GA",
     "effectiveFrom": "2026-07-01", "effectiveTo": "2027-06-30", "recordStatus": "on_file"},
    {"policyNumber": "WC-SIM-10140", "employerName": "Redfern Roofing", "state": "FL",
     "effectiveFrom": "2025-10-01", "effectiveTo": "2026-09-30", "recordStatus": "on_file"},
]


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_mode: Literal["ok", "unavailable", "slow"] = "ok"
    # ok | down (503) | timeout (hang, record NOT stored) | accept_then_drop (record stored, response withheld)
    claims_mode: Literal["ok", "down", "timeout", "accept_then_drop"] = "ok"
    fault_count: int | None = Field(None, description="Apply claims_mode to this many requests, then revert to ok. None = until changed")
    hang_seconds: float = 8.0


class _Loss(BaseModel):
    model_config = ConfigDict(extra="allow")
    date: str | None
    description: str


class Fnol(BaseModel):
    """What the simulated receiver requires. Deliberately different from our canonical model."""
    model_config = ConfigDict(extra="allow")
    externalRef: str = Field(min_length=3)
    insured: dict
    worker: dict
    loss: _Loss
    approval: dict


def create_sim_app(db_path: Path) -> FastAPI:
    db_path.parent.mkdir(parents=True, exist_ok=True)

    def conn() -> sqlite3.Connection:
        c = sqlite3.connect(db_path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        return c

    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS received (idempotency_key TEXT PRIMARY KEY, receipt_id TEXT, received_at TEXT,
                                             body_hash TEXT, body_json TEXT);
        CREATE TABLE IF NOT EXISTS control (id INTEGER PRIMARY KEY CHECK (id=1), json TEXT);
        CREATE TABLE IF NOT EXISTS request_log (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, api TEXT, mode TEXT, result TEXT);
        """)

    def get_control() -> Control:
        with conn() as c:
            r = c.execute("SELECT json FROM control WHERE id=1").fetchone()
        return Control.model_validate_json(r["json"]) if r else Control()

    def set_control(ctl: Control) -> None:
        with conn() as c:
            c.execute("INSERT INTO control(id, json) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET json=excluded.json",
                      (ctl.model_dump_json(),))

    def log(api: str, mode: str, result: str) -> None:
        with conn() as c:
            c.execute("INSERT INTO request_log(at, api, mode, result) VALUES (?,?,?,?)",
                      (datetime.now(timezone.utc).isoformat(timespec="milliseconds"), api, mode, result))

    app = FastAPI(title="Claims Workflow Lab - SIMULATED external systems", version="0.1.0",
                  description="Project-local stand-ins for a policy lookup API and a downstream claims system. "
                              "Fictional data only. Not a real carrier interface.")

    @app.get("/sim/health")
    def health():
        return {"ok": True, "simulated": True}

    @app.get("/sim/control", tags=["fault injection"])
    def read_control() -> Control:
        return get_control()

    @app.post("/sim/control", tags=["fault injection"])
    def write_control(ctl: Control) -> Control:
        set_control(ctl)
        return ctl

    @app.get("/sim/policy/v1/policies/search", tags=["simulated policy API"])
    def search(employer_name: str | None = Query(None), policy_number: str | None = Query(None)):
        ctl = get_control()
        if ctl.policy_mode == "unavailable":
            log("policy", ctl.policy_mode, "503")
            raise HTTPException(503, "simulated outage")
        if ctl.policy_mode == "slow":
            time.sleep(ctl.hang_seconds)
        norm = lambda s: " ".join((s or "").lower().replace(",", " ").replace(".", " ").split())
        matches = [p for p in POLICIES
                   if (policy_number and norm(policy_number) == norm(p["policyNumber"]))
                   or (employer_name and norm(employer_name) and norm(p["employerName"]) in norm(employer_name))]
        log("policy", ctl.policy_mode, f"{len(matches)} match")
        return {"simulated": True, "matches": matches,
                "note": "Record lookup only. An empty result is not a statement about coverage."}

    @app.post("/sim/claims-system/v1/fnol", tags=["simulated claims system"], status_code=201)
    async def receive(request: Request, idempotency_key: str = Header(min_length=8)):
        import asyncio
        raw = await request.body()
        ctl = get_control()
        mode = ctl.claims_mode
        if mode != "ok" and ctl.fault_count is not None:
            left = ctl.fault_count - 1
            set_control(ctl.model_copy(update={"fault_count": left, "claims_mode": mode} if left > 0
                                       else {"fault_count": None, "claims_mode": "ok"}))
        if mode == "down":
            log("claims", mode, "503")
            return JSONResponse({"error": "simulated outage"}, status_code=503)
        if mode == "timeout":
            log("claims", mode, "hung before storing")
            await asyncio.sleep(ctl.hang_seconds)
            return JSONResponse({"error": "simulated hang"}, status_code=504)
        try:
            body = json.loads(raw)
            Fnol.model_validate(body)
        except Exception as e:
            log("claims", mode, "422")
            return JSONResponse({"error": "record does not meet the simulated FNOL v1 requirements", "detail": str(e)[:400]},
                                status_code=422)
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        with conn() as c:
            c.execute("BEGIN IMMEDIATE")
            prior = c.execute("SELECT * FROM received WHERE idempotency_key=?", (idempotency_key,)).fetchone()
            if prior is None:
                receipt = {"receiptId": "SIMRCPT-" + uuid.uuid4().hex[:10].upper(),
                           "receivedAt": datetime.now(timezone.utc).isoformat(timespec="milliseconds")}
                c.execute("INSERT INTO received VALUES (?,?,?,?,?)",
                          (idempotency_key, receipt["receiptId"], receipt["receivedAt"], digest, json.dumps(body)))
            c.execute("COMMIT")
        if prior is not None and prior["body_hash"] != digest:
            log("claims", mode, "409 key reuse")
            return JSONResponse({"error": "Idempotency-Key was already used with different content"}, status_code=409)
        if prior is not None:
            log("claims", mode, "200 duplicate")
            return JSONResponse({"simulated": True, "duplicate": True, "receiptId": prior["receipt_id"],
                                 "receivedAt": prior["received_at"]}, status_code=200)
        if mode == "accept_then_drop":
            log("claims", mode, "stored, response withheld")
            await asyncio.sleep(ctl.hang_seconds)
        else:
            log("claims", mode, "201")
        return {"simulated": True, "duplicate": False, **receipt}

    @app.get("/sim/claims-system/v1/fnol", tags=["simulated claims system"])
    def list_received():
        with conn() as c:
            rs = c.execute("SELECT idempotency_key, receipt_id, received_at, body_json FROM received ORDER BY received_at").fetchall()
        return {"simulated": True, "count": len(rs),
                "records": [{"idempotencyKey": r["idempotency_key"], "receiptId": r["receipt_id"],
                             "receivedAt": r["received_at"], "body": json.loads(r["body_json"])} for r in rs]}

    @app.get("/sim/request-log", tags=["fault injection"])
    def request_log(limit: int = 30):
        with conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM request_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

    return app


def app_from_env() -> FastAPI:
    from ..settings import Settings
    return create_sim_app(Settings().sim_db_path)
