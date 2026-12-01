"""Deterministic canonical identity.

Rules
-----
1. A STRONG key is an identity: jurisdiction-scoped licence number, state
   registry (entity) id, FEIN. A strong-key hit *is* that business.
2. A WEAK key is a hint. ``phone`` and ``address`` may attach a record on
   their own. ``name_city`` and ``dba_city`` may only confirm a match, or
   combine with each other.
3. A record that two different businesses both claim is NEVER merged. It goes
   to ``identity_review``, the businesses are held out of every cohort, and a
   human decides. A wrong merge silently spends one business's single initial
   contact on a different company and cannot be undone; a held record costs a day.

Aliases are only ever added, so a phone change keeps the old number's history.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from . import normalize as nz
from .db import now_iso

ATTACHING_WEAK = {"phone", "address"}
CONFIRMING_WEAK = {"name_city", "dba_city"}


@dataclass(frozen=True)
class Resolution:
    action: str                    # MATCHED | CREATED | HELD | UNMATCHED
    canonical_id: int | None = None
    review_id: int | None = None


def candidate_aliases(rec) -> list[tuple[str, str, str]]:
    """(kind, strength, value) keys a record carries, strongest first."""
    keys: list[tuple[str, str, str]] = []
    if getattr(rec, "license_no", None):
        keys.append(("license", "STRONG", nz.credential(rec.jurisdiction, rec.license_type, rec.license_no)))
    if getattr(rec, "entity_id", None):
        keys.append(("entity_id", "STRONG", rec.entity_id.strip().upper()))
    fein = nz.fein(getattr(rec, "fein", None))
    if fein:
        keys.append(("fein", "STRONG", fein))
    phone = nz.phone_e164(rec.phone)
    if phone:
        keys.append(("phone", "WEAK", phone))
    addr = nz.address(rec.street, rec.postal)
    if addr:
        keys.append(("address", "WEAK", addr))
    loc = nz.locality(rec.city)
    if loc:
        name = nz.company(rec.legal_name)
        if name:
            keys.append(("name_city", "WEAK", f"{name}|{loc}"))
        dba = nz.company(rec.dba)
        if dba and dba != name:
            keys.append(("dba_city", "WEAK", f"{dba}|{loc}"))
    return keys


def _owners(conn: sqlite3.Connection, keys) -> dict[str, set[int]]:
    found: dict[str, set[int]] = {}
    for kind, _strength, value in keys:
        row = conn.execute("SELECT canonical_id FROM canonical_alias WHERE kind = ? AND value = ?",
                           (kind, value)).fetchone()
        if row:
            found.setdefault(kind, set()).add(row["canonical_id"])
    return found


def claimants(owners: dict[str, set[int]]) -> set[int]:
    """Businesses this record is evidence for, applying the strong/weak rules."""
    claims: set[int] = set()
    for kind in ("license", "entity_id", "fein", *ATTACHING_WEAK):
        claims |= owners.get(kind, set())
    confirm_hits: dict[int, int] = {}
    for kind in CONFIRMING_WEAK:
        for cid in owners.get(kind, set()):
            confirm_hits[cid] = confirm_hits.get(cid, 0) + 1
    # a confirming key counts only alongside another key for the same business,
    # or when both name and DBA agree
    for cid, hits in confirm_hits.items():
        if hits >= 2:
            claims.add(cid)
    return claims


def resolve(conn: sqlite3.Connection, rec, *, source: str, create: bool = True) -> Resolution:
    """Match a record to one business, create one, or hold it for review.
    Caller owns the transaction."""
    keys = candidate_aliases(rec)
    owners = _owners(conn, keys)
    claims = claimants(owners)

    if len(claims) > 1:
        review_id = _hold_for_review(conn, rec, sorted(claims),
                                     reason="record matches more than one business")
        return Resolution("HELD", review_id=review_id)
    if len(claims) == 1:
        cid = next(iter(claims))
        _attach(conn, cid, keys, source)
        _refresh_facts(conn, cid, rec)
        return Resolution("MATCHED", canonical_id=cid)
    if not create:
        return Resolution("UNMATCHED")
    cid = _create(conn, rec)
    _attach(conn, cid, keys, source)
    return Resolution("CREATED", canonical_id=cid)


def _attach(conn: sqlite3.Connection, cid: int, keys, source: str) -> None:
    ts = now_iso()
    for kind, strength, value in keys:
        # INSERT OR IGNORE: an alias already owned (by this or, for a weak
        # confirming key, another business) is left exactly as it is
        conn.execute(
            "INSERT OR IGNORE INTO canonical_alias (canonical_id, kind, strength, value, source, added_at)"
            " VALUES (?, ?, ?, ?, ?, ?)", (cid, kind, strength, value, source, ts))


def _create(conn: sqlite3.Connection, rec) -> int:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO canonical_business (display_name, phone_e164, street, city, postal, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (rec.dba or rec.legal_name, nz.phone_e164(rec.phone), (rec.street or "").strip() or None,
         (rec.city or "").strip() or None, (rec.postal or "").strip() or None, ts, ts))
    return cur.lastrowid


def _refresh_facts(conn: sqlite3.Connection, cid: int, rec) -> None:
    """Fill gaps only; never overwrite a known contact fact."""
    conn.execute(
        "UPDATE canonical_business SET"
        " phone_e164 = COALESCE(phone_e164, ?), street = COALESCE(street, ?),"
        " city = COALESCE(city, ?), postal = COALESCE(postal, ?)"
        " WHERE id = ?",
        (nz.phone_e164(rec.phone), (rec.street or "").strip() or None,
         (rec.city or "").strip() or None, (rec.postal or "").strip() or None, cid))


def _hold_for_review(conn: sqlite3.Connection, rec, candidate_ids: list[int], reason: str) -> int:
    key = hashlib.sha256(json.dumps([rec.ref, candidate_ids]).encode()).hexdigest()
    conn.execute(
        "INSERT OR IGNORE INTO identity_review (decision_key, record_ref, record_summary, candidate_ids,"
        " reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (key, rec.ref, f"{rec.legal_name} / {rec.city or '?'}", json.dumps(candidate_ids), reason, now_iso()))
    review_id = conn.execute("SELECT id FROM identity_review WHERE decision_key = ?", (key,)).fetchone()["id"]
    conn.execute(
        f"UPDATE canonical_business SET status = 'REVIEW_HOLD', status_reason = 'identity review #{review_id}'"
        f" WHERE status = 'ACTIVE' AND id IN ({','.join('?' * len(candidate_ids))})", candidate_ids)
    return review_id


def resolve_review(conn: sqlite3.Connection, review_id: int, canonical_id: int, rec=None) -> None:
    """A human picked the right business. Attach held events, release holds
    that no other open review still needs. Caller owns the transaction."""
    review = conn.execute("SELECT * FROM identity_review WHERE id = ?", (review_id,)).fetchone()
    if review is None or review["status"] != "OPEN":
        raise ValueError(f"review {review_id} is not open")
    candidates = json.loads(review["candidate_ids"])
    if canonical_id not in candidates:
        raise ValueError(f"business {canonical_id} is not a candidate of review {review_id}")
    if rec is not None:
        _attach(conn, canonical_id, candidate_aliases(rec), source=f"review:{review_id}")
    conn.execute("UPDATE regulatory_event SET canonical_id = ?, pending_review_id = NULL"
                 " WHERE pending_review_id = ?", (canonical_id, review_id))
    conn.execute("UPDATE identity_review SET status = 'RESOLVED', resolved_canonical_id = ?, resolved_at = ?"
                 " WHERE id = ?", (canonical_id, now_iso(), review_id))
    for cid in candidates:
        still_open = conn.execute(
            "SELECT 1 FROM identity_review WHERE status = 'OPEN' AND EXISTS"
            " (SELECT 1 FROM json_each(candidate_ids) WHERE value = ?)", (cid,)).fetchone()
        if not still_open:
            conn.execute("UPDATE canonical_business SET status = 'ACTIVE', status_reason = NULL"
                         " WHERE id = ? AND status = 'REVIEW_HOLD'", (cid,))
