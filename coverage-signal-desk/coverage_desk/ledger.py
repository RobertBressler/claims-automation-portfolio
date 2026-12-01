"""Contact ledger: a business receives at most ONE initial contact, ever.

That is not a code path. It is the partial unique index
``contact_attempt_one_initial`` plus the ``contact_attempt_consumes`` trigger,
which claims the attempt and consumes the business in one INSERT. Two
browser tabs, a double tap, a replayed orchestration run and next week's
regeneration all collide on that index and exactly one wins. Losers are
shown the attempt that won - not an error, and not a phone number.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import outbox
from .db import now_iso, tx

OUTCOMES = {"QUOTE_REQUESTED", "COVERAGE_CONFIRMED", "NOT_INTERESTED",
            "VOICEMAIL", "WRONG_NUMBER", "DO_NOT_CONTACT"}


class LedgerError(RuntimeError):
    pass


class AlreadyClaimed(LedgerError):
    def __init__(self, winner: sqlite3.Row):
        self.winner = dict(winner)
        super().__init__(f"business {winner['canonical_id']} already had its initial contact"
                         f" (attempt #{winner['id']} by {winner['claimed_by']} at {winner['claimed_at']})")


class ClaimRefused(LedgerError):
    pass


def initial_attempt(conn: sqlite3.Connection, canonical_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM contact_attempt WHERE canonical_id = ? AND attempt_type = 'INITIAL'",
                        (canonical_id,)).fetchone()


def claim_initial(conn: sqlite3.Connection, *, canonical_id: int, work_item_id: int, cohort_date: date,
                  claimed_by: str) -> sqlite3.Row:
    """Claim the one initial contact. Returns the attempt (with the phone to dial)."""
    ts = now_iso()
    day = cohort_date.isoformat()
    try:
        with tx(conn):
            cur = conn.execute(
                # One statement: the row exists only if every precondition holds
                # at the moment of the write.
                "INSERT INTO contact_attempt (canonical_id, work_item_id, cohort_date, phone_e164, claimed_by, claimed_at)"
                " SELECT b.id, w.id, ce.cohort_date, b.phone_e164, ?, ?"
                "   FROM canonical_business b"
                "   JOIN work_item w     ON w.canonical_id = b.id AND w.id = ? AND w.status = 'OPEN'"
                "   JOIN cohort_entry ce ON ce.work_item_id = w.id AND ce.cohort_date = ?"
                "  WHERE b.id = ? AND b.status = 'ACTIVE' AND b.phone_e164 IS NOT NULL"
                "    AND NOT EXISTS (SELECT 1 FROM suppression s WHERE (s.kind = 'canonical' AND s.value = CAST(b.id AS TEXT))"
                "                                                    OR (s.kind = 'phone' AND s.value = b.phone_e164))",
                (claimed_by, ts, work_item_id, day, canonical_id))
            if cur.rowcount == 0:
                raise ClaimRefused(_why_refused(conn, canonical_id, work_item_id, day))
            attempt = conn.execute("SELECT * FROM contact_attempt WHERE id = ?", (cur.lastrowid,)).fetchone()
            outbox.enqueue(conn, kind="contact_claimed", key=f"attempt:{attempt['id']}:claimed",
                           payload={"canonical_id": canonical_id, "attempt_id": attempt["id"],
                                    "claimed_by": claimed_by, "claimed_at": ts})
            return attempt
    except sqlite3.IntegrityError as exc:
        winner = initial_attempt(conn, canonical_id)
        if winner is not None:
            raise AlreadyClaimed(winner) from None
        raise ClaimRefused(str(exc)) from None
    except ClaimRefused:
        winner = initial_attempt(conn, canonical_id)
        if winner is not None:
            raise AlreadyClaimed(winner) from None
        raise


def _why_refused(conn: sqlite3.Connection, canonical_id: int, work_item_id: int, day: str) -> str:
    b = conn.execute("SELECT status, phone_e164 FROM canonical_business WHERE id = ?", (canonical_id,)).fetchone()
    if b is None:
        return "unknown business"
    if b["status"] != "ACTIVE":
        return f"business is {b['status']}"
    if not b["phone_e164"]:
        return "no phone on file"
    if not conn.execute("SELECT 1 FROM cohort_entry WHERE work_item_id = ? AND cohort_date = ?",
                        (work_item_id, day)).fetchone():
        return f"work item {work_item_id} is not in the {day} cohort"
    return "business or phone is on the do-not-contact list"


def complete(conn: sqlite3.Connection, attempt_id: int, outcome: str, notes: str | None = None) -> None:
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}; expected one of {sorted(OUTCOMES)}")
    ts = now_iso()
    with tx(conn):
        a = conn.execute("SELECT * FROM contact_attempt WHERE id = ?", (attempt_id,)).fetchone()
        if a is None:
            raise LedgerError(f"no attempt #{attempt_id}")
        conn.execute("UPDATE contact_attempt SET outcome = ?, notes = ?, completed_at = ? WHERE id = ?",
                     (outcome, notes, ts, attempt_id))
        if outcome == "DO_NOT_CONTACT":
            suppress(conn, canonical_id=a["canonical_id"], phone=a["phone_e164"],
                     reason="requested during contact", source=f"attempt:{attempt_id}")
        outbox.enqueue(conn, kind="contact_outcome", key=f"attempt:{attempt_id}:outcome",
                       payload={"canonical_id": a["canonical_id"], "attempt_id": attempt_id,
                                "outcome": outcome, "completed_at": ts})


def suppress(conn: sqlite3.Connection, *, canonical_id: int | None = None, phone: str | None = None,
             reason: str, source: str) -> None:
    """Additive do-not-contact. Caller owns the transaction."""
    ts = now_iso()
    if canonical_id is not None:
        conn.execute("INSERT OR IGNORE INTO suppression (kind, value, reason, source, added_at)"
                     " VALUES ('canonical', ?, ?, ?, ?)", (str(canonical_id), reason, source, ts))
        conn.execute("UPDATE canonical_business SET status = 'SUPPRESSED', status_reason = ?, updated_at = ?"
                     " WHERE id = ? AND status <> 'SUPPRESSED'", (reason, ts, canonical_id))
    if phone:
        conn.execute("INSERT OR IGNORE INTO suppression (kind, value, reason, source, added_at)"
                     " VALUES ('phone', ?, ?, ?, ?)", (phone, reason, source, ts))


def counts(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT COALESCE(outcome, 'OPEN') AS o, count(*) AS n FROM contact_attempt GROUP BY 1")
    return {r["o"]: r["n"] for r in rows}
