"""Workflow A HTTP API: intake, review, approval, delivery."""
from __future__ import annotations

import secrets
from typing import Any

import httpx
import yaml
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..contract.models import (Approval, Correction, FIELD_SPECS, FormReport, IntakeResult, ResolveDiscrepancy)
from ..db import audit, now_iso, row, rows
from . import claims as cl
from . import delivery
from .intake import CARRIER_FORMATS, map_form

router = APIRouter(prefix="/api/v1")


# ------------------------------------------------------------ local reviewer sign-in
class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer_id: str
    demo_pin: str


def load_reviewers(request: Request) -> dict[str, dict]:
    data = yaml.safe_load(request.app.state.settings.reviewers_path.read_text())
    return {r["id"]: r for r in data["reviewers"]}


def reviewer(request: Request) -> str:
    """Dependency: resolve the bearer token to a signed-in local reviewer, or refuse."""
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    if token:
        with request.app.state.db.tx() as c:
            r = row(c, "SELECT reviewer_id FROM reviewer_sessions WHERE token=?", token)
            if r:
                c.execute("UPDATE reviewer_sessions SET last_seen_at=? WHERE token=?", (now_iso(), token))
                return r["reviewer_id"]
    raise HTTPException(401, "Sign in as a local reviewer to use the staff workbench")


@router.get("/auth/reviewers", tags=["auth"])
def list_reviewers(request: Request):
    return [{"id": r["id"], "name": r["name"], "role": r["role"]} for r in load_reviewers(request).values()]


@router.post("/auth/login", tags=["auth"])
def login(body: Login, request: Request):
    r = load_reviewers(request).get(body.reviewer_id)
    if not r or not secrets.compare_digest(str(r["demo_pin"]), body.demo_pin):
        with request.app.state.db.tx() as c:
            audit(c, "reviewer_login_failed", body.reviewer_id)
        raise HTTPException(401, "Unknown reviewer or wrong demo PIN")
    token = secrets.token_urlsafe(24)
    with request.app.state.db.tx() as c:
        c.execute("INSERT INTO reviewer_sessions(token, reviewer_id, created_at, last_seen_at) VALUES (?,?,?,?)",
                  (token, r["id"], now_iso(), now_iso()))
        audit(c, "reviewer_login", r["id"])
    return {"token": token, "reviewer_id": r["id"], "name": r["name"], "role": r["role"]}


# ------------------------------------------------------------ intake
def _finish_intake(request: Request, result: dict) -> IntakeResult:
    st = request.app.state
    outcome = "not_repeated_for_duplicate"
    if not result["duplicate"]:
        outcome = delivery.policy_lookup(st.db, st.settings, result["claim_id"])
    with st.db.read() as c:
        open_d = [d["field"] for d in rows(c, "SELECT field FROM discrepancies WHERE claim_id=? AND status='open'", result["claim_id"])]
    return IntakeResult(**result, open_discrepancies=open_d, policy_lookup=outcome)


@router.post("/intake/form", tags=["intake"], response_model=IntakeResult,
             summary="Submit a fictional report (workbench form or JSON)")
def intake_form(report: FormReport, request: Request,
                claim_id: str | None = Query(None, description="Attach to an existing claim instead of creating one")):
    with request.app.state.db.tx() as c:
        result = cl.ingest(c, map_form(report), report.model_dump(exclude_none=True), "form/1", claim_id)
    return _finish_intake(request, result)


@router.post("/intake/carrier/{format_id}", tags=["intake"], response_model=IntakeResult,
             summary="Submit a report in one of the SIMULATED carrier formats")
def intake_carrier(format_id: str, request: Request, payload: dict[str, Any] = Body(...),
                   claim_id: str | None = Query(None, description="Attach to an existing claim instead of creating one")):
    if format_id not in CARRIER_FORMATS:
        raise HTTPException(404, f"unknown format {format_id!r}; available: {sorted(CARRIER_FORMATS)}")
    model, mapper, _ = CARRIER_FORMATS[format_id]
    try:
        parsed = model.model_validate(payload)
    except ValidationError as e:
        with request.app.state.db.tx() as c:
            audit(c, "submission_rejected", f"source:{format_id}", errors=len(e.errors()))
        raise HTTPException(422, {"error": f"payload is not valid {format_id}",
                                  "problems": [f"{'/'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()]})
    with request.app.state.db.tx() as c:
        result = cl.ingest(c, mapper(parsed), payload, format_id, claim_id)
    return _finish_intake(request, result)


@router.get("/intake/formats", tags=["intake"])
def formats():
    return {k: {"description": v[2], "simulated": True, "json_schema": v[0].model_json_schema()} for k, v in CARRIER_FORMATS.items()}


# ------------------------------------------------------------ review
@router.get("/claims", tags=["review"])
def queue(request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.read() as c:
        return [cl.claim_summary(c, r) for r in rows(c, "SELECT * FROM claims ORDER BY created_at DESC")]


@router.get("/claims/{claim_id}", tags=["review"])
def detail(claim_id: str, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.read() as c:
        return cl.claim_detail(c, claim_id)


@router.get("/fields", tags=["review"])
def fields():
    return FIELD_SPECS


@router.post("/claims/{claim_id}/corrections", tags=["review"], summary="Reviewer corrects (or sets) a field")
def correct(claim_id: str, body: Correction, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        fid = cl.reviewer_fact(c, claim_id, who, body.field, body.state, body.value, body.note)
    return {"fact_id": fid, "recorded_by": who}


class Accept(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=3)


@router.post("/claims/{claim_id}/facts/{fact_id}/accept", tags=["review"], summary="Reviewer accepts a source's value")
def accept(claim_id: str, fact_id: int, body: Accept, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        fid = cl.accept_fact(c, claim_id, who, fact_id, body.note)
    return {"fact_id": fid, "recorded_by": who}


@router.post("/claims/{claim_id}/discrepancies/{disc_id}/resolve", tags=["review"])
def resolve(claim_id: str, disc_id: int, body: ResolveDiscrepancy, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        d = row(c, "SELECT * FROM discrepancies WHERE id=? AND claim_id=?", disc_id, claim_id)
        if not d:
            raise cl.NotFound(f"discrepancy {disc_id} not found")
        if d["status"] != "open":
            raise cl.Conflict(f"discrepancy is already {d['status']}")
        if body.accept_fact_id is not None:
            fid = cl.accept_fact(c, claim_id, who, body.accept_fact_id, body.note)
        elif body.state is not None:
            fid = cl.reviewer_fact(c, claim_id, who, d["field"], body.state, body.value, body.note)
        else:
            raise cl.Invalid("give accept_fact_id, or state (+ value) for a correction")
    return {"fact_id": fid, "resolved_by": who}


@router.post("/claims/{claim_id}/tasks/{task_id}/close", tags=["review"])
def close_task(claim_id: str, task_id: int, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        cur = c.execute("UPDATE tasks SET status='done', closed_at=?, closed_by=? WHERE id=? AND claim_id=? AND status='open'",
                        (now_iso(), who, task_id, claim_id))
        if not cur.rowcount:
            raise cl.NotFound("open task not found")
        audit(c, "task_closed", who, claim_id=claim_id, task_id=task_id)
    return {"ok": True}


@router.post("/claims/{claim_id}/policy-lookup", tags=["review"], summary="Retry the simulated policy lookup")
def retry_lookup(claim_id: str, request: Request, who: str = Depends(reviewer)):
    st = request.app.state
    with st.db.read() as c:
        if not row(c, "SELECT id FROM claims WHERE id=?", claim_id):
            raise cl.NotFound(f"claim {claim_id} not found")
    return {"outcome": delivery.policy_lookup(st.db, st.settings, claim_id, who)}


# ------------------------------------------------------------ approval + delivery
@router.post("/claims/{claim_id}/approve", tags=["approval and delivery"],
             summary="Explicit reviewer approval. Refused (409) while blockers remain")
def approve(claim_id: str, body: Approval, request: Request, who: str = Depends(reviewer)):
    db = request.app.state.db
    try:
        with db.tx() as c:
            return cl.approve(c, claim_id, who, body.note)
    except cl.Conflict as e:
        with db.tx() as c:          # the refusal itself belongs in the audit trail
            audit(c, "approval_refused", who, claim_id=claim_id, blockers=e.reasons or [str(e)])
        raise


@router.post("/claims/{claim_id}/submit", tags=["approval and delivery"],
             summary="Queue an approved claim for the simulated claims system. Refused (409) unless approved")
def submit(claim_id: str, request: Request, who: str = Depends(reviewer)):
    st = request.app.state
    try:
        with st.db.tx() as c:
            out = delivery.create_delivery(c, st.settings, claim_id, who)
    except cl.Conflict as e:
        with st.db.tx() as c:
            audit(c, "submission_refused", who, claim_id=claim_id, reason=str(e))
        raise
    if out["created"] and not st.settings.background_workers:
        out["status"] = delivery.attempt_delivery(st.db, st.settings, out["delivery_id"])
    return out


@router.post("/deliveries/{delivery_id}/retry", tags=["approval and delivery"])
def manual_retry(delivery_id: str, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        delivery.retry_delivery(c, delivery_id, who)
    return {"ok": True}


# ------------------------------------------------------------ demo controls (proxy to the simulator)
@router.get("/demo/sim", tags=["demo controls"])
def sim_state(request: Request, who: str = Depends(reviewer)):
    base = request.app.state.settings.sim_base_url
    try:
        return {"reachable": True, "control": httpx.get(f"{base}/sim/control", timeout=2).json(),
                "received": httpx.get(f"{base}/sim/claims-system/v1/fnol", timeout=2).json()}
    except httpx.HTTPError as e:
        return {"reachable": False, "error": f"simulator not reachable ({type(e).__name__})"}


@router.post("/demo/sim", tags=["demo controls"])
def sim_set(request: Request, body: dict[str, Any] = Body(...), who: str = Depends(reviewer)):
    base = request.app.state.settings.sim_base_url
    try:
        r = httpx.post(f"{base}/sim/control", json=body, timeout=2)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"simulator not reachable ({type(e).__name__})")
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.json())
    with request.app.state.db.tx() as c:
        audit(c, "sim_fault_mode_changed", who, **body)
    return r.json()
