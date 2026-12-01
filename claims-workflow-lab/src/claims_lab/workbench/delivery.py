"""Policy lookup and outbound delivery to the SIMULATED claims-system API.

Delivery is a persistent outbox:
  * one delivery per (claim, approval version) - the idempotency key
  * every attempt is written down before the HTTP call is made
  * timeouts and 5xx are retried a bounded number of times with backoff
  * the same Idempotency-Key is sent every time, so if the receiver accepted
    the record but the response was lost (or this app restarted mid-call),
    the retry gets the original receipt back instead of creating a duplicate
"""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

import httpx

from ..db import Database, audit, new_id, now_iso, row, rows, upsert_task, utcnow
from ..settings import Settings
from .claims import Conflict, NotFound, field_views, refresh

RECEIVER = "SIMULATED claims-system API (project-local)"


# ------------------------------------------------------------ policy lookup
def policy_lookup(db: Database, settings: Settings, claim_id: str, actor: str = "system") -> str:
    """Query the simulated policy API. A failed lookup is recorded as 'unavailable' -
    a system condition - and is never turned into a statement about coverage."""
    with db.read() as c:
        views = field_views(c, claim_id)
    query = {k: views[f]["value"] for k, f in (("employer_name", "employer_name"), ("policy_number", "policy_number"))
             if views[f]["status"] == "known"}
    outcome, result, error = "not_attempted", None, None
    if query:
        try:
            r = httpx.get(f"{settings.sim_base_url}/sim/policy/v1/policies/search", params=query,
                          timeout=settings.policy_timeout_s)
            if r.status_code == 200:
                result = r.json()
                outcome = "match_found" if result.get("matches") else "no_match_returned"
            else:
                outcome, error = "unavailable", f"HTTP {r.status_code} from simulated policy API"
        except httpx.HTTPError as e:
            outcome, error = "unavailable", f"{type(e).__name__}: simulated policy API did not answer"
    else:
        error = "no employer name or policy number known yet"
    with db.tx() as c:
        c.execute("INSERT INTO policy_lookups(claim_id, at, outcome, query_json, result_json, error) VALUES (?,?,?,?,?,?)",
                  (claim_id, now_iso(), outcome, json.dumps(query), json.dumps(result) if result else None, error))
        audit(c, "policy_lookup", actor, claim_id=claim_id, outcome=outcome, query=query, error=error)
        refresh(c, claim_id)
    return outcome


# ------------------------------------------------------------ outbound mapping
def _tri(v: dict) -> str:
    if v["status"] == "known":
        return "yes" if v["value"] else "no"
    return v["status"]          # unknown | not_provided - passed on explicitly, never as "no"


def _txt(v: dict) -> str | None:
    return v["value"] if v["status"] == "known" else None


def build_fnol_payload(c: sqlite3.Connection, claim_id: str) -> dict:
    """Map the canonical claim to the simulated receiver's 'FNOL v1' shape."""
    cl = row(c, "SELECT * FROM claims WHERE id=?", claim_id)
    v = field_views(c, claim_id)
    doi, dor = v["date_of_injury"]["value"] or {}, v["date_reported"]["value"] or {}
    return {
        "dataLabel": "SYNTHETIC DEMO DATA - NOT A REAL CLAIM",
        "externalRef": claim_id,
        "intakePath": "pending_human_review",
        "approval": {"approvedBy": cl["approved_by"], "approvedAt": cl["approved_at"], "version": cl["approval_version"]},
        "insured": {"name": _txt(v["employer_name"]), "policyNumber": _txt(v["policy_number"]),
                    "state": _txt(v["jurisdiction_state"])},
        "worker": {"name": _txt(v["claimant_name"])},
        "loss": {"date": doi.get("value"), "datePrecision": doi.get("precision"), "reportedDate": dor.get("value"),
                 "description": _txt(v["incident_description"]), "bodyPart": _txt(v["body_part"]),
                 "injuryAsDescribed": _txt(v["injury_description"])},
        "treatment": {"received": _tri(v["treatment_received"]), "setting": _txt(v["treatment_level"])},
        "workStatus": {"missedWork": _tri(v["missed_work"]), "ableToWork": _tri(v["able_to_work"]),
                       "paidLeaveUsed": _tri(v["paid_leave_used"]), "reducedHours": _tri(v["reduced_hours"]),
                       "restrictions": _tri(v["restrictions"]), "restrictionNotes": _txt(v["restrictions_detail"]),
                       "modifiedDutyAvailable": _tri(v["modified_duty_available"])},
        "outstandingInformation": _txt(v["outstanding_information"]),
    }


# ------------------------------------------------------------ outbox
def create_delivery(c: sqlite3.Connection, settings: Settings, claim_id: str, reviewer: str) -> dict:
    cl = row(c, "SELECT * FROM claims WHERE id=?", claim_id)
    if not cl:
        raise NotFound(f"claim {claim_id} not found")
    if cl["review_status"] != "approved":
        audit(c, "submission_refused", reviewer, claim_id=claim_id, reason="not approved")
        raise Conflict("claim has not been approved for submission", ["A reviewer must approve this claim first"])
    key = f"{claim_id}:approval-v{cl['approval_version']}"
    existing = row(c, "SELECT * FROM deliveries WHERE idempotency_key=?", key)
    if existing:
        return {"delivery_id": existing["id"], "status": existing["status"], "created": False}
    did, ts = new_id("DLV"), now_iso()
    c.execute("INSERT INTO deliveries(id, claim_id, idempotency_key, approval_version, approved_by, payload_json, status,"
              " max_attempts, next_attempt_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
              (did, claim_id, key, cl["approval_version"], cl["approved_by"],
               json.dumps(build_fnol_payload(c, claim_id)), "pending", settings.delivery_max_attempts, ts, ts, ts))
    audit(c, "delivery_queued", reviewer, claim_id=claim_id, delivery_id=did, idempotency_key=key, receiver=RECEIVER)
    return {"delivery_id": did, "status": "pending", "created": True}


def attempt_delivery(db: Database, settings: Settings, delivery_id: str) -> str:
    """Make one delivery attempt. Returns the resulting status."""
    with db.tx() as c:
        d = row(c, "SELECT * FROM deliveries WHERE id=?", delivery_id)
        if not d or d["status"] not in ("pending", "retry_scheduled"):
            return d["status"] if d else "missing"
        n = d["attempts"] + 1
        c.execute("UPDATE deliveries SET status='in_progress', attempts=?, updated_at=? WHERE id=?", (n, now_iso(), delivery_id))
        aid = c.execute("INSERT INTO delivery_attempts(delivery_id, attempt_no, started_at) VALUES (?,?,?)",
                        (delivery_id, n, now_iso())).lastrowid
    http_status, outcome, detail, receipt = None, "", "", None
    try:
        r = httpx.post(f"{settings.sim_base_url}/sim/claims-system/v1/fnol", content=d["payload_json"],
                       headers={"Idempotency-Key": d["idempotency_key"], "Content-Type": "application/json"},
                       timeout=settings.delivery_timeout_s)
        http_status = r.status_code
        if r.status_code in (200, 201):
            receipt = r.json()
            outcome = "accepted" if r.status_code == 201 else "confirmed_already_received"
            detail = ("receiver created the record" if r.status_code == 201 else
                      "receiver already held this record under the same idempotency key "
                      "(an earlier response was lost, or this is a replay); no duplicate was created")
        elif 400 <= r.status_code < 500:
            outcome, detail = "rejected", f"receiver rejected the record: {r.text[:300]}"
        else:
            outcome, detail = "server_error", f"HTTP {r.status_code}"
    except httpx.TimeoutException:
        outcome, detail = "timeout", (f"no response within {settings.delivery_timeout_s}s; "
                                      "the receiver may or may not have accepted the record")
    except httpx.HTTPError as e:
        outcome, detail = "connection_error", type(e).__name__
    with db.tx() as c:
        c.execute("UPDATE delivery_attempts SET finished_at=?, outcome=?, http_status=?, detail=? WHERE id=?",
                  (now_iso(), outcome, http_status, detail, aid))
        if receipt is not None:
            status, nxt = "delivered", None
        elif outcome == "rejected":
            status, nxt = "failed_rejected", None
        elif n >= d["max_attempts"]:
            status, nxt = "failed_exhausted", None
        else:
            backoff = settings.delivery_backoff_s[min(n - 1, len(settings.delivery_backoff_s) - 1)]
            status, nxt = "retry_scheduled", (utcnow() + timedelta(seconds=backoff)).isoformat(timespec="milliseconds")
        c.execute("UPDATE deliveries SET status=?, next_attempt_at=COALESCE(?, next_attempt_at), receipt_json=?,"
                  " last_error=?, updated_at=? WHERE id=?",
                  (status, nxt, json.dumps(receipt) if receipt else None,
                   None if receipt else detail, now_iso(), delivery_id))
        audit(c, "delivery_attempt", "delivery-worker", claim_id=d["claim_id"], delivery_id=delivery_id, attempt=n,
              outcome=outcome, http_status=http_status, status=status, detail=detail)
        if status == "failed_exhausted":
            upsert_task(c, d["claim_id"], f"delivery:{delivery_id}", "Delivery failed after all retries - follow up manually",
                        f"{n} attempts made. Last result: {detail}. The receiver's state is unknown; "
                        "a manual retry re-uses the same idempotency key and cannot create a duplicate.")
        if status == "failed_rejected":
            upsert_task(c, d["claim_id"], f"delivery:{delivery_id}", "Receiver rejected the record - correct and re-approve", detail)
    return status


def retry_delivery(c: sqlite3.Connection, delivery_id: str, reviewer: str) -> None:
    """Reviewer-initiated retry after retries were exhausted. Same idempotency key."""
    d = row(c, "SELECT * FROM deliveries WHERE id=?", delivery_id)
    if not d:
        raise NotFound(f"delivery {delivery_id} not found")
    if d["status"] != "failed_exhausted":
        raise Conflict(f"delivery is {d['status']}; only an exhausted delivery can be retried manually")
    c.execute("UPDATE deliveries SET status='retry_scheduled', max_attempts=attempts+?, next_attempt_at=?, updated_at=?"
              " WHERE id=?", (2, now_iso(), now_iso(), delivery_id))
    audit(c, "delivery_manual_retry", reviewer, claim_id=d["claim_id"], delivery_id=delivery_id)


def run_due(db: Database, settings: Settings) -> list[tuple[str, str]]:
    with db.read() as c:
        due = [r["id"] for r in rows(c, "SELECT id FROM deliveries WHERE status IN ('pending','retry_scheduled')"
                                        " AND next_attempt_at<=? ORDER BY created_at", now_iso())]
    return [(d, attempt_delivery(db, settings, d)) for d in due]


def recover_after_restart(db: Database) -> int:
    """Called at startup. A delivery left 'in_progress' means the process died
    mid-call: we do not know whether the receiver got it, so we retry with the
    same idempotency key and let the receiver tell us."""
    with db.tx() as c:
        stuck = rows(c, "SELECT id, claim_id, attempts, max_attempts FROM deliveries WHERE status='in_progress'")
        for d in stuck:
            c.execute("UPDATE delivery_attempts SET finished_at=?, outcome='interrupted_by_restart',"
                      " detail='process stopped before a response was recorded; receiver state unknown'"
                      " WHERE delivery_id=? AND finished_at IS NULL", (now_iso(), d["id"]))
            c.execute("UPDATE deliveries SET status='retry_scheduled', next_attempt_at=?, max_attempts=?, updated_at=? WHERE id=?",
                      (now_iso(), max(d["max_attempts"], d["attempts"] + 1), now_iso(), d["id"]))
            audit(c, "delivery_recovered_after_restart", "delivery-worker", claim_id=d["claim_id"], delivery_id=d["id"])
    return len(stuck)
