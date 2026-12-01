"""Human review: corrections and decisions. The only code path that can create a downstream posting.

Rules enforced here (not in the UI, so they hold for any caller):
- Only a signed-in demo user with the adjuster or supervisor role can correct or decide.
- Decisions carry the version the reviewer saw; a stale version is refused (409-style).
- Approval requires every blocking issue to be resolved or overridden with a written reason.
- Security flags (suspected prompt injection, suspicious model output) can only be overridden
  by a supervisor. Unreadable / failed extractions and unknown claim numbers cannot be
  approved at all - the reviewer must correct, request information, or reject.
- Approval posts document data only. There is no path to pay, reserve, authorise treatment
  or decide compensability; the payload states this explicitly.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from .. import audit
from ..db import Tx
from ..extraction import evidence
from ..models import FIELD_LABELS, FieldResult, NormalizedExtraction, ValidationIssue
from ..pipeline import SECURITY_CODES, Gateway
from ..security import injection

USERS = {
    "a.rivera": {"name": "Alex Rivera", "role": "adjuster", "title": "Claims Adjuster"},
    "k.osei": {"name": "Kim Osei", "role": "supervisor", "title": "Claims Supervisor"},
}
NOT_APPROVABLE = {"UNREADABLE_DOCUMENT", "EXTRACTION_FAILED", "UNSUPPORTED_DOCUMENT_TYPE", "CLAIM_NUMBER_UNKNOWN",
                  "CLAIMS_SYSTEM_UNAVAILABLE", "SSN_MISMATCH", "CLAIMANT_NAME_MISMATCH"}  # possible misfiled records
CORRECTABLE = set(evidence.N_FIELDS)
SCOPE_NOTE = ("Reviewed document data accepted into the claim file. Bills are forwarded to bill review, not approved "
              "for payment. No compensability decision, treatment authorisation, reserve change or payment is made "
              "or implied by this posting.")


class ReviewError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _user(actor: str) -> dict:
    u = USERS.get(actor)
    if not u:
        raise ReviewError("a signed-in claims user is required", 401)
    return u


def _item(conn, work_item_id: int):
    r = conn.execute("SELECT * FROM work_items WHERE id=?", (work_item_id,)).fetchone()
    if not r:
        raise ReviewError("work item not found", 404)
    return r


def _check_version(item, expected_version: int) -> None:
    if int(expected_version) != item["version"]:
        raise ReviewError("this item changed since you opened it; reload and review again", 409)


def correct(gw: Gateway, work_item_id: int, field: str, new_value: str, reason: str, actor: str,
            expected_version: int) -> int:
    user = _user(actor)
    item = _item(gw.conn, work_item_id)
    _check_version(item, expected_version)
    if item["status"] in ("approved", "rejected"):
        raise ReviewError("decided items cannot be changed", 409)
    if field not in CORRECTABLE:
        raise ReviewError(f"field {field!r} cannot be corrected")
    if len((reason or "").strip()) < 5:
        raise ReviewError("a reason is required for every correction")
    if (why := injection.suspicious_value(new_value)):
        raise ReviewError(f"the corrected value {why}; enter the plain value only")
    norm = evidence._normalize(field, new_value) if new_value.strip() else None
    if new_value.strip() and norm is None:
        raise ReviewError(f"{new_value!r} is not a valid {FIELD_LABELS.get(field, field).lower()}")
    with Tx(gw.conn) as c:
        fresh = c.execute("SELECT version FROM work_items WHERE id=?", (work_item_id,)).fetchone()
        if fresh["version"] != item["version"]:
            raise ReviewError("this item changed since you opened it; reload and review again", 409)
        last = c.execute("SELECT id, result FROM extractions WHERE document_id=? ORDER BY id DESC LIMIT 1",
                         (item["document_id"],)).fetchone()
        ex = NormalizedExtraction.model_validate_json(last["result"]) if last and last["result"] else NormalizedExtraction()
        f = ex.fields.setdefault(field, FieldResult(name=field))
        if f.note and f.note.startswith("withheld: model value") and user["role"] != "supervisor":
            raise ReviewError("this field was withheld as suspicious model output; a supervisor must correct it", 403)
        old_value = f.value
        f.value, f.status, f.note = norm, "corrected", f"corrected by {actor}: {reason.strip()}"
        if last:
            c.execute("UPDATE extractions SET result=? WHERE id=?", (ex.model_dump_json(), last["id"]))
        c.execute("INSERT INTO corrections(work_item_id, field, old_value, new_value, reason, actor, created_at) "
                  "VALUES (?,?,?,?,?,?,?)", (work_item_id, field, json.dumps(old_value), json.dumps(norm), reason.strip(),
                                             actor, audit.now()))
        c.execute("UPDATE work_items SET version=version+1 WHERE id=?", (work_item_id,))
    audit.record(gw.conn, actor, "field.corrected", f"work_item:{work_item_id}", field=field)
    gw.revalidate(item["document_id"])
    return _item(gw.conn, work_item_id)["version"]


def default_request_text(item, ex: NormalizedExtraction) -> str:
    issues = [ValidationIssue(**i) for i in json.loads(item["issues"])]
    lines = [i.message for i in issues if i.code in ("MISSING_REQUIRED_FIELD", "DATE_OF_INJURY_CONFLICT", "SSN_MISMATCH",
                                                      "CLAIM_NUMBER_UNKNOWN", "BILL_TOTAL_MISMATCH", "INVALID_NPI",
                                                      "WAGE_PERIOD_SUM_MISMATCH", "UNREADABLE_DOCUMENT")]
    lines += [m.value for m in ex.missing_information if m.value]
    body = "\n".join(f"  {n}. {t}" for n, t in enumerate(lines, 1)) or "  1. (describe the information needed)"
    return ("Please provide the following so we can complete our review of this document "
            f"(claim {item['matched_claim'] or item['claim_number'] or 'not yet identified'}):\n{body}\n"
            "Please respond within 10 days (demonstration deadline; real deadlines are jurisdiction-specific).")


def decide(gw: Gateway, work_item_id: int, decision: str, actor: str, expected_version: int,
           overrides: dict[str, str] | None = None, reason: str = "", request_text: str | None = None) -> dict:
    user = _user(actor)
    item = _item(gw.conn, work_item_id)
    _check_version(item, expected_version)
    if decision not in ("approve", "reject", "request_info"):
        raise ReviewError("unknown decision")
    if item["status"] not in ("pending_review", "needs_info"):
        raise ReviewError(f"item is already {item['status'].replace('_', ' ')}", 409)
    overrides = {k: v.strip() for k, v in (overrides or {}).items() if v and v.strip()}
    issues = [ValidationIssue(**i) for i in json.loads(item["issues"])]
    _, ex = gw.latest_extraction(item["document_id"])
    result: dict = {"decision": decision}

    if decision == "approve":
        blocking = {i.code for i in issues if i.severity == "blocking"}
        hard = blocking & NOT_APPROVABLE
        if hard:
            raise ReviewError("cannot approve while these remain: " + ", ".join(sorted(hard)) +
                              ". Correct the data, request information, or reject.", 422)
        missing = [code for code in sorted(blocking) if len(overrides.get(code, "")) < 10]
        if missing:
            raise ReviewError("each blocking issue needs a written override reason (10+ characters): " + ", ".join(missing), 422)
        if (blocking & SECURITY_CODES) and user["role"] != "supervisor":
            raise ReviewError("security flags can only be overridden by a claims supervisor", 403)
        if not item["matched_claim"]:
            raise ReviewError("the document is not matched to an open claim", 422)
    elif decision == "reject" and len(reason.strip()) < 5:
        raise ReviewError("a rejection reason is required")
    elif decision == "request_info":
        request_text = (request_text or "").strip() or default_request_text(item, ex)

    now = audit.now()
    with Tx(gw.conn) as c:
        fresh = c.execute("SELECT status, version FROM work_items WHERE id=?", (work_item_id,)).fetchone()
        if fresh["version"] != item["version"] or fresh["status"] not in ("pending_review", "needs_info"):
            raise ReviewError("this item changed while you were deciding; reload", 409)
        last = c.execute("SELECT result FROM extractions WHERE document_id=? ORDER BY id DESC LIMIT 1",
                         (item["document_id"],)).fetchone()
        ex = NormalizedExtraction.model_validate_json(last["result"]) if last and last["result"] else NormalizedExtraction()
        dec_id = c.execute("INSERT INTO decisions(work_item_id, decision, actor, actor_role, reason, overrides, request_text, "
                           "version, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                           (work_item_id, decision, actor, user["role"], reason.strip() or None, json.dumps(overrides),
                            request_text, item["version"], now)).lastrowid
        status = {"approve": "approved", "reject": "rejected", "request_info": "needs_info"}[decision]
        c.execute("UPDATE work_items SET status=?, updated_at=? WHERE id=?", (status, now, work_item_id))
        if decision == "approve":
            payload = build_payload(item, ex, actor, dec_id)
            key = hashlib.sha256(f"work-item:{work_item_id}:v{item['version']}".encode()).hexdigest()
            c.execute("INSERT INTO outbox(work_item_id, idempotency_key, claim_number, payload, status, next_attempt_at, "
                      "created_at, updated_at) VALUES (?,?,?,?, 'pending', ?, ?, ?)",
                      (work_item_id, key, item["matched_claim"], json.dumps(payload, sort_keys=True),
                       datetime.now(UTC).isoformat(timespec="seconds"), now, now))
            result["idempotency_key"] = key
    audit.record(gw.conn, actor, f"decision.{decision}", f"work_item:{work_item_id}", role=user["role"],
                 overrides=sorted(overrides), version=item["version"])
    return result


def build_payload(item, ex: NormalizedExtraction, actor: str, decision_id: int) -> dict:
    fields = {k: f.value for k, f in ex.fields.items() if f.status in ("supported", "corrected") and f.value is not None}
    fields.pop("claimant_ssn_last4", None)  # identifiers stay in the claim system; not re-sent
    return {
        "document_id": item["document_id"],
        "document_type": item["document_type"],
        "claim_number": item["matched_claim"],
        "fields": fields,
        "line_items": [li.model_dump(include={"cpt", "date_of_service", "units", "charge"})
                       for li in ex.line_items if li.status == "supported"],
        "approved_by": actor,
        "approval_id": decision_id,
        "scope": SCOPE_NOTE,
    }
