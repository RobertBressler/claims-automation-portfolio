"""Transactional outbox for approved postings.

Approval writes one outbox row in the same transaction as the decision (unique per work item,
with a stable idempotency key). A dispatcher delivers due rows to the claims system:
  201/200  -> delivered, receipt stored (200 = the system already had it: idempotent replay)
  5xx/timeout/connection error -> retry with exponential backoff, up to MAX_ATTEMPTS
  other 4xx -> dead letter (needs a person); a person can re-queue it
Because the key never changes, a retry after a lost response cannot create a second posting.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from .. import audit
from ..db import DB, Tx
from .claims_client import ClaimsClient, PermanentError

MAX_ATTEMPTS = 5
BACKOFF_BASE_S = 2
BACKOFF_CAP_S = 60
SENDING_LEASE_S = 60  # a row left in 'sending' longer than this (crash mid-delivery) is picked up again


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def backoff(attempts: int) -> int:
    return min(BACKOFF_CAP_S, BACKOFF_BASE_S ** attempts)


def dispatch_due(conn: DB, client: ClaimsClient, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    with Tx(conn) as c:
        rows = c.execute(
            "SELECT * FROM outbox WHERE (status IN ('pending','retry') AND next_attempt_at <= ?) "
            "OR (status = 'sending' AND updated_at <= ?) ORDER BY id",
            (_iso(now), _iso(now - timedelta(seconds=SENDING_LEASE_S)))).fetchall()
        for r in rows:
            c.execute("UPDATE outbox SET status='sending', updated_at=? WHERE id=?", (_iso(now), r["id"]))
    for r in rows:
        attempts = r["attempts"] + 1
        try:
            receipt = client.post(r["claim_number"], r["idempotency_key"], r["payload"])
        except Exception as e:  # noqa: BLE001 - TransientError and anything unexpected (e.g. a malformed 200 body)
            if isinstance(e, PermanentError):
                _dead(conn, r, attempts, e, now)
                continue
            dead = attempts >= MAX_ATTEMPTS
            nxt = now + timedelta(seconds=backoff(attempts))
            with Tx(conn) as c:
                c.execute("UPDATE outbox SET status=?, attempts=?, next_attempt_at=?, last_error=?, updated_at=? WHERE id=?",
                          ("dead" if dead else "retry", attempts, _iso(nxt), str(e)[:300], _iso(now), r["id"]))
            audit.record(conn, "integration", "posting.dead_letter" if dead else "posting.retry_scheduled",
                         f"outbox:{r['id']}", attempt=attempts, error=str(e)[:200],
                         next_attempt_at=None if dead else _iso(nxt))
            continue
        rec = {"transaction_id": receipt.transaction_id, "received_at": receipt.received_at,
               "idempotent_replay": receipt.replay, "http_status": receipt.http_status}
        with Tx(conn) as c:
            c.execute("UPDATE outbox SET status='delivered', attempts=?, transaction_id=?, receipt=?, last_error=NULL, "
                      "updated_at=? WHERE id=?", (attempts, receipt.transaction_id, json.dumps(rec), _iso(now), r["id"]))
        audit.record(conn, "integration", "posting.delivered", f"outbox:{r['id']}", attempt=attempts,
                     transaction_id=receipt.transaction_id, idempotent_replay=receipt.replay)
    return len(rows)


def _dead(conn: DB, r, attempts: int, e: Exception, now: datetime) -> None:
    with Tx(conn) as c:
        c.execute("UPDATE outbox SET status='dead', attempts=?, last_error=?, updated_at=? WHERE id=?",
                  (attempts, str(e)[:300], _iso(now), r["id"]))
    audit.record(conn, "integration", "posting.rejected_by_claims_system", f"outbox:{r['id']}", attempt=attempts,
                 error=str(e)[:200])


def requeue(conn: DB, outbox_id: int, actor: str) -> bool:
    with Tx(conn) as c:
        cur = c.execute("UPDATE outbox SET status='pending', attempts=0, next_attempt_at=?, updated_at=? "
                        "WHERE id=? AND status='dead'", (_iso(datetime.now(UTC)), _iso(datetime.now(UTC)), outbox_id))
        ok = cur.rowcount == 1
    if ok:
        audit.record(conn, actor, "posting.requeued", f"outbox:{outbox_id}")
    return ok
