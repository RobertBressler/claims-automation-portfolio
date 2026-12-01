"""Claim store: append-only facts, computed current values, discrepancies, tasks.

Nothing here overwrites data. A correction is a new fact; the current value of
a field is *computed* from the fact history by `resolve_field`.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from ..contract.models import CORE_FIELDS, FIELD_SPECS, REQUIRED_FIELDS, DateValue
from ..db import audit, new_id, now_iso, row, rows
from .intake import Mapping, normalize_date


class Conflict(Exception):
    """Request is well-formed but not allowed in the current state (HTTP 409)."""

    def __init__(self, message: str, reasons: list[str] | None = None):
        super().__init__(message)
        self.reasons = reasons or []


class Invalid(Exception):
    """Semantically invalid input (HTTP 422)."""


class NotFound(Exception):
    pass


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def content_hash(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode()).hexdigest()


# ------------------------------------------------------------ value handling
def validate_value(field: str, state: str, value: Any) -> Any:
    """Check a value against the field's kind and return its canonical form."""
    spec = FIELD_SPECS.get(field)
    if spec is None:
        raise Invalid(f"unknown field {field!r}")
    if state == "unknown":
        if value is not None:
            raise Invalid(f"{field}: an 'unknown' fact must not carry a value")
        return None
    kind = spec["kind"]
    if kind == "tri":
        if not isinstance(value, bool):
            raise Invalid(f"{field}: expected true or false (use state 'unknown' when not known)")
        return value
    if kind == "enum":
        if value not in spec["values"]:
            raise Invalid(f"{field}: {value!r} is not one of {spec['values']}")
        return value
    if kind == "date":
        if isinstance(value, str):
            dv = normalize_date(value, "iso")
            if dv is None:
                raise Invalid(f"{field}: {value!r} is not an ISO date (YYYY-MM-DD or YYYY-MM)")
            return dv.model_dump()
        try:
            return DateValue.model_validate(value).model_dump()
        except Exception as e:  # pydantic ValidationError
            raise Invalid(f"{field}: invalid date value ({e.errors()[0]['msg']})") from e
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f"{field}: expected non-empty text")
    return value.strip()


def same_value(field: str, a: Any, b: Any) -> bool:
    """Do two known values agree? Dates agree when one is a coarser form of the other."""
    kind = FIELD_SPECS[field]["kind"]
    if kind == "date":
        va, vb = (a or {}).get("value"), (b or {}).get("value")
        if va is None or vb is None:
            return (a or {}).get("raw") == (b or {}).get("raw")
        return va.startswith(vb) or vb.startswith(va)
    if kind == "text":
        return " ".join(str(a).lower().split()) == " ".join(str(b).lower().split())
    return a == b


def _fact(r: dict) -> dict:
    return {
        "fact_id": r["id"], "field": r["field"], "state": r["state"],
        "value": json.loads(r["value_json"]) if r["value_json"] is not None else None,
        "source_kind": r["source_kind"], "source_ref": r["source_ref"], "origin_ref": r["origin_ref"],
        "observed_seq": r["observed_seq"], "observed_at": r["observed_at"],
        "recorded_at": r["recorded_at"], "recorded_by": r["recorded_by"],
        "evidence": json.loads(r["evidence_json"]), "note": r["note"],
    }


def resolve_field(field: str, facts: list[dict]) -> dict:
    """Compute a field's current status from its fact history.

    * A reviewer's decision stands until a *later* source disagrees with it.
    * Within one source (one carrier record, one interview) the latest turn
      wins - by `observed_seq`, not arrival order - so that is a correction.
    * Different sources giving different known values is a conflict.
    * "unknown" never beats, and never conflicts with, a known value.
    """
    out = {"status": "not_provided", "value": None, "current_fact_id": None, "conflict_fact_ids": []}
    if not facts:
        return out
    reviewer = [f for f in facts if f["source_kind"] == "reviewer"]
    decided = max(reviewer, key=lambda f: f["fact_id"]) if reviewer else None
    latest: dict[tuple, dict] = {}
    for f in facts:
        if f["source_kind"] == "reviewer":
            continue
        key = (f["source_kind"], f["source_ref"])
        if key not in latest or (f["observed_seq"], f["fact_id"]) > (latest[key]["observed_seq"], latest[key]["fact_id"]):
            latest[key] = f
    candidates = list(latest.values())
    if decided:
        later = [f for f in candidates if f["fact_id"] > decided["fact_id"] and f["state"] == "known"
                 and not (decided["state"] == "known" and same_value(field, f["value"], decided["value"]))]
        if later:
            out.update(status="conflict", conflict_fact_ids=sorted([decided["fact_id"]] + [f["fact_id"] for f in later]))
            return out
        out.update(status=decided["state"], value=decided["value"], current_fact_id=decided["fact_id"])
        return out
    known = [f for f in candidates if f["state"] == "known"]
    if not known:
        f = max(candidates, key=lambda f: f["fact_id"])
        out.update(status="unknown", current_fact_id=f["fact_id"])
        return out
    groups: list[list[dict]] = []
    for f in known:
        for g in groups:
            if same_value(field, g[0]["value"], f["value"]):
                g.append(f)
                break
        else:
            groups.append([f])
    if len(groups) > 1:
        out.update(status="conflict", conflict_fact_ids=sorted(f["fact_id"] for f in known))
        return out
    # Agreeing sources: prefer the most precise (longest) date, else the latest.
    best = max(known, key=lambda f: (len(str((f["value"] or {}).get("value") or "")) if isinstance(f["value"], dict) else 0,
                                     f["fact_id"]))
    out.update(status="known", value=best["value"], current_fact_id=best["fact_id"])
    return out


def field_views(c: sqlite3.Connection, claim_id: str) -> dict[str, dict]:
    by_field: dict[str, list[dict]] = {name: [] for name in FIELD_SPECS}
    for r in rows(c, "SELECT * FROM facts WHERE claim_id=? ORDER BY id", claim_id):
        by_field.setdefault(r["field"], []).append(_fact(r))
    views = {}
    for name, spec in FIELD_SPECS.items():
        res = resolve_field(name, by_field[name])
        views[name] = {"field": name, "label": spec["label"], "kind": spec["kind"],
                       "status": res["status"], "value": res["value"],
                       "current_fact_id": res["current_fact_id"],
                       "conflict_fact_ids": res["conflict_fact_ids"], "history": by_field[name]}
    return views


# ------------------------------------------------------------ writes
def add_fact(c: sqlite3.Connection, claim_id: str, field: str, state: str, value: Any, *,
             source_kind: str, source_ref: str, origin_ref: str | None, recorded_by: str,
             evidence: list[dict], observed_at: str | None = None, observed_seq: int = 0,
             note: str | None = None) -> int:
    value = validate_value(field, state, value)
    ts = now_iso()
    cur = c.execute(
        "INSERT INTO facts(claim_id, field, state, value_json, source_kind, source_ref, origin_ref, observed_seq,"
        " observed_at, recorded_at, recorded_by, evidence_json, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (claim_id, field, state, None if value is None else json.dumps(value), source_kind, source_ref,
         origin_ref, observed_seq, observed_at or ts, ts, recorded_by, json.dumps(evidence), note))
    return cur.lastrowid


def refresh(c: sqlite3.Connection, claim_id: str) -> dict[str, dict]:
    """Recompute discrepancies and derived administrative tasks after any change."""
    views = field_views(c, claim_id)
    desired: dict[str, tuple[str, str]] = {}
    for name, v in views.items():
        sig = ",".join(map(str, v["conflict_fact_ids"]))
        c.execute("UPDATE discrepancies SET status='superseded', resolved_at=? WHERE claim_id=? AND field=?"
                  " AND status='open' AND signature<>?", (now_iso(), claim_id, name, sig))
        if v["status"] == "conflict":
            cur = c.execute("INSERT OR IGNORE INTO discrepancies(claim_id, field, signature, opened_at) VALUES (?,?,?,?)",
                            (claim_id, name, sig, now_iso()))
            if cur.rowcount:
                audit(c, "discrepancy_opened", "system", claim_id=claim_id, field=name, fact_ids=v["conflict_fact_ids"])
            desired[f"conflict:{name}"] = (f"Resolve conflicting information: {v['label']}",
                                           "Sources disagree. Review the evidence and accept or correct a value.")
        elif name in REQUIRED_FIELDS and v["status"] == "not_provided":
            desired[f"missing:{name}"] = (f"Obtain missing information: {v['label']}", "No source has provided this yet.")
        elif name in REQUIRED_FIELDS and v["status"] == "unknown":
            desired[f"unknown:{name}"] = (f"Follow up: {v['label']} was reported as unknown",
                                          "The source explicitly did not know. This is not a 'no'.")
    last = row(c, "SELECT outcome FROM policy_lookups WHERE claim_id=? ORDER BY id DESC LIMIT 1", claim_id)
    if last and last["outcome"] == "unavailable":
        desired["policy:unavailable"] = ("Retry employer/policy lookup",
                                         "The simulated policy API was unavailable. That is a system error, not evidence about coverage.")
    elif last and last["outcome"] == "no_match_returned":
        desired["policy:no_match"] = ("Verify employer and policy details manually",
                                      "The simulated policy API returned no matching record for the details given. "
                                      "This is not a coverage determination.")
    for key, (title, detail) in desired.items():
        cur = c.execute("INSERT OR IGNORE INTO tasks(claim_id, task_key, title, detail, created_at) VALUES (?,?,?,?,?)",
                        (claim_id, key, title, detail, now_iso()))
        if not cur.rowcount:   # condition came back after having cleared
            c.execute("UPDATE tasks SET status='open', closed_at=NULL, closed_by=NULL WHERE claim_id=? AND task_key=?"
                      " AND status='done' AND closed_by='system'", (claim_id, key))
    for t in rows(c, "SELECT id, task_key FROM tasks WHERE claim_id=? AND status='open'", claim_id):
        prefix = t["task_key"].split(":", 1)[0]
        if prefix in ("conflict", "missing", "unknown", "policy") and t["task_key"] not in desired:
            c.execute("UPDATE tasks SET status='done', closed_at=?, closed_by='system' WHERE id=?", (now_iso(), t["id"]))
    return views


def create_claim(c: sqlite3.Connection, origin: str, actor: str) -> str:
    claim_id = new_id("CLM")
    c.execute("INSERT INTO claims(id, created_at, origin) VALUES (?,?,?)", (claim_id, now_iso(), origin))
    audit(c, "claim_created", actor, claim_id=claim_id, origin=origin)
    return claim_id


def ingest(c: sqlite3.Connection, mapping: Mapping, raw: dict, fmt: str, attach_to: str | None = None) -> dict:
    """Store an inbound payload verbatim and record its mapped facts. Idempotent per payload."""
    digest = content_hash(raw)
    record_id = mapping.source_record_id or new_id("REC")
    same = row(c, "SELECT * FROM submissions WHERE source_system=? AND source_record_id=? AND content_hash=?",
               mapping.source_system, record_id, digest)
    if same:
        return {"claim_id": same["claim_id"], "submission_id": same["id"], "duplicate": True, "facts_recorded": 0,
                "issues": [], "unmapped_keys": []}
    earlier = row(c, "SELECT claim_id FROM submissions WHERE source_system=? AND source_record_id=? LIMIT 1",
                  mapping.source_system, record_id)
    if earlier:                      # an update of a record we already hold
        claim_id = earlier["claim_id"]
        if attach_to and attach_to != claim_id:
            raise Conflict(f"source record {record_id} already belongs to claim {claim_id}")
    elif attach_to:
        if not row(c, "SELECT id FROM claims WHERE id=?", attach_to):
            raise NotFound(f"claim {attach_to} not found")
        claim_id = attach_to
    else:
        claim_id = create_claim(c, mapping.source_system, f"source:{mapping.source_system}")
    _guard_not_delivered(c, claim_id)
    sub_id = new_id("SUB")
    ts = now_iso()
    c.execute("INSERT INTO submissions(id, claim_id, source_system, source_record_id, format, received_at, raw_json,"
              " content_hash) VALUES (?,?,?,?,?,?,?,?)",
              (sub_id, claim_id, mapping.source_system, record_id, fmt, ts, json.dumps(raw), digest))
    for f in mapping.facts:
        add_fact(c, claim_id, f.field, f.state, f.value, source_kind=mapping.source_system, source_ref=record_id,
                 origin_ref=sub_id, recorded_by=f"source:{mapping.source_system}",
                 evidence=[{"kind": "source_field", "ref": f"{sub_id}#{f.pointer}",
                            "quote": None if f.raw is None else str(f.raw)}])
    for issue in mapping.issues:
        c.execute("INSERT OR IGNORE INTO tasks(claim_id, task_key, title, detail, created_at) VALUES (?,?,?,?,?)",
                  (claim_id, "issue:" + content_hash(issue)[:12], "Clarify a value that could not be normalised", issue, ts))
    audit(c, "submission_received", f"source:{mapping.source_system}", claim_id=claim_id, submission_id=sub_id,
          format=fmt, source_record_id=record_id, facts=len(mapping.facts), issues=mapping.issues,
          update_of_existing_record=bool(earlier))
    _revoke_approval(c, claim_id, "new source data received")
    refresh(c, claim_id)
    return {"claim_id": claim_id, "submission_id": sub_id, "duplicate": False, "facts_recorded": len(mapping.facts),
            "issues": mapping.issues, "unmapped_keys": mapping.unmapped_keys}


def _guard_not_delivered(c: sqlite3.Connection, claim_id: str) -> None:
    d = row(c, "SELECT id, status FROM deliveries WHERE claim_id=? ORDER BY created_at DESC LIMIT 1", claim_id)
    if d and d["status"] not in ("failed_rejected",):
        raise Conflict(f"claim {claim_id} has delivery {d['id']} ({d['status']}); it is frozen. "
                       "Amending a submitted record is outside this demo.")


def _revoke_approval(c: sqlite3.Connection, claim_id: str, why: str) -> None:
    cl = row(c, "SELECT review_status FROM claims WHERE id=?", claim_id)
    if cl and cl["review_status"] == "approved":
        c.execute("UPDATE claims SET review_status='needs_review', approved_by=NULL, approved_at=NULL WHERE id=?", (claim_id,))
        audit(c, "approval_revoked", "system", claim_id=claim_id, reason=why)


def reviewer_fact(c: sqlite3.Connection, claim_id: str, reviewer: str, field: str, state: str, value: Any,
                  note: str, accepted_fact_id: int | None = None) -> int:
    if not row(c, "SELECT id FROM claims WHERE id=?", claim_id):
        raise NotFound(f"claim {claim_id} not found")
    _guard_not_delivered(c, claim_id)
    before = field_views(c, claim_id)[field]
    fid = add_fact(c, claim_id, field, state, value, source_kind="reviewer", source_ref=reviewer, origin_ref=None,
                   recorded_by=reviewer, note=note,
                   evidence=[{"kind": "reviewer_note", "ref": reviewer, "quote": note}])
    audit(c, "reviewer_accepted_value" if accepted_fact_id else "reviewer_corrected_value", reviewer, claim_id=claim_id,
          field=field, before={"status": before["status"], "value": before["value"]},
          after={"state": state, "value": value}, accepted_fact_id=accepted_fact_id, note=note, fact_id=fid)
    c.execute("UPDATE discrepancies SET status='resolved', resolved_at=?, resolved_by=?, resolution_fact_id=?"
              " WHERE claim_id=? AND field=? AND status='open'", (now_iso(), reviewer, fid, claim_id, field))
    _revoke_approval(c, claim_id, f"{field} changed after approval")
    refresh(c, claim_id)
    return fid


def accept_fact(c: sqlite3.Connection, claim_id: str, reviewer: str, fact_id: int, note: str) -> int:
    r = row(c, "SELECT * FROM facts WHERE id=? AND claim_id=?", fact_id, claim_id)
    if not r:
        raise NotFound(f"fact {fact_id} not found on claim {claim_id}")
    f = _fact(r)
    return reviewer_fact(c, claim_id, reviewer, f["field"], f["state"], f["value"], note, accepted_fact_id=fact_id)


# ------------------------------------------------------------ approval
def approval_blockers(c: sqlite3.Connection, claim_id: str, views: dict | None = None) -> list[str]:
    views = views or field_views(c, claim_id)
    out = []
    for name in CORE_FIELDS:
        if views[name]["status"] != "known":
            out.append(f"{views[name]['label']} is {views[name]['status'].replace('_', ' ')}")
    for name, v in views.items():
        if v["status"] == "conflict":
            out.append(f"Unresolved conflict on {v['label']}")
    for e in rows(c, "SELECT reason_code FROM escalations WHERE claim_id=? AND status='open'", claim_id):
        out.append(f"Escalation {e['reason_code']} has no human disposition")
    for h in rows(c, "SELECT id, status FROM handoffs WHERE claim_id=? AND status IN ('requested','waiting','accepted','active')", claim_id):
        out.append(f"Handoff {h['id']} is still {h['status']}")
    return out


def approve(c: sqlite3.Connection, claim_id: str, reviewer: str, note: str) -> dict:
    cl = row(c, "SELECT * FROM claims WHERE id=?", claim_id)
    if not cl:
        raise NotFound(f"claim {claim_id} not found")
    _guard_not_delivered(c, claim_id)
    blockers = approval_blockers(c, claim_id)
    if blockers:
        audit(c, "approval_refused", reviewer, claim_id=claim_id, blockers=blockers)
        raise Conflict("claim cannot be approved yet", blockers)
    version = cl["approval_version"] + 1
    c.execute("UPDATE claims SET review_status='approved', approval_version=?, approved_by=?, approved_at=?,"
              " approval_note=? WHERE id=?", (version, reviewer, now_iso(), note, claim_id))
    audit(c, "submission_approved", reviewer, claim_id=claim_id, approval_version=version, note=note)
    return {"claim_id": claim_id, "review_status": "approved", "approval_version": version, "approved_by": reviewer}


# ------------------------------------------------------------ read model
def claim_summary(c: sqlite3.Connection, cl: dict) -> dict:
    cid = cl["id"]
    views = field_views(c, cid)
    esc = rows(c, "SELECT reason_code, priority, status FROM escalations WHERE claim_id=?", cid)
    open_esc = [e for e in esc if e["status"] == "open"]
    order = {"emergency": 3, "urgent": 2, "review": 1}
    d = row(c, "SELECT status FROM deliveries WHERE claim_id=? ORDER BY created_at DESC LIMIT 1", cid)
    h = row(c, "SELECT status FROM handoffs WHERE claim_id=? ORDER BY requested_at DESC LIMIT 1", cid)
    return {
        "claim_id": cid, "created_at": cl["created_at"], "origin": cl["origin"], "review_status": cl["review_status"],
        "claimant_name": views["claimant_name"]["value"], "employer_name": views["employer_name"]["value"],
        "date_of_injury": (views["date_of_injury"]["value"] or {}).get("value") if views["date_of_injury"]["value"] else None,
        "missing": [n for n in REQUIRED_FIELDS if views[n]["status"] == "not_provided"],
        "conflicts": [n for n, v in views.items() if v["status"] == "conflict"],
        "open_tasks": c.execute("SELECT COUNT(*) FROM tasks WHERE claim_id=? AND status='open'", (cid,)).fetchone()[0],
        "open_escalations": [e["reason_code"] for e in open_esc],
        "top_priority": max((e["priority"] for e in open_esc), key=lambda p: order.get(p, 0), default=None),
        "delivery_status": d["status"] if d else None, "handoff_status": h["status"] if h else None,
    }


def _loads(rs: list[dict], *cols: str) -> list[dict]:
    for r in rs:
        for col in cols:
            if r.get(col) is not None:
                r[col[:-5]] = json.loads(r.pop(col))
            else:
                r.pop(col, None)
    return rs


def claim_detail(c: sqlite3.Connection, claim_id: str) -> dict:
    cl = row(c, "SELECT * FROM claims WHERE id=?", claim_id)
    if not cl:
        raise NotFound(f"claim {claim_id} not found")
    views = field_views(c, claim_id)
    sessions = rows(c, "SELECT id, state, question_id, created_at, updated_at, last_seq FROM sessions WHERE claim_id=?", claim_id)
    turns = []
    for s in sessions:
        turns += rows(c, "SELECT session_id, seq, speaker, text, at, event_id FROM turns WHERE session_id=? ORDER BY id", s["id"])
    deliveries = _loads(rows(c, "SELECT * FROM deliveries WHERE claim_id=? ORDER BY created_at", claim_id),
                        "payload_json", "receipt_json")
    for d in deliveries:
        d["history"] = rows(c, "SELECT attempt_no, started_at, finished_at, outcome, http_status, detail"
                               " FROM delivery_attempts WHERE delivery_id=? ORDER BY id", d["id"])
    handoffs = rows(c, "SELECT * FROM handoffs WHERE claim_id=? ORDER BY requested_at", claim_id)
    for h in handoffs:
        h["transitions"] = rows(c, "SELECT at, from_status, to_status, actor, note FROM handoff_transitions"
                                   " WHERE handoff_id=? ORDER BY id", h["id"])
        h["messages"] = rows(c, "SELECT sender, sender_id, text, at FROM messages WHERE handoff_id=? ORDER BY id", h["id"])
    return {
        "summary": claim_summary(c, cl),
        "claim": cl,
        "fields": list(views.values()),
        "approval_blockers": approval_blockers(c, claim_id, views),
        "discrepancies": rows(c, "SELECT * FROM discrepancies WHERE claim_id=? ORDER BY id", claim_id),
        "tasks": rows(c, "SELECT * FROM tasks WHERE claim_id=? ORDER BY status DESC, id", claim_id),
        "submissions": _loads(rows(c, "SELECT * FROM submissions WHERE claim_id=? ORDER BY received_at", claim_id), "raw_json"),
        "policy_lookups": _loads(rows(c, "SELECT * FROM policy_lookups WHERE claim_id=? ORDER BY id", claim_id),
                                 "query_json", "result_json"),
        "escalations": _loads(rows(c, "SELECT * FROM escalations WHERE claim_id=? ORDER BY id", claim_id), "evidence_json"),
        "sessions": sessions, "turns": turns, "handoffs": handoffs, "deliveries": deliveries,
        "timeline": _loads(rows(c, "SELECT at, actor, kind, session_id, detail_json FROM audit WHERE claim_id=? ORDER BY id", claim_id),
                           "detail_json"),
    }
