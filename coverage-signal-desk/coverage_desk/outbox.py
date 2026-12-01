"""Transactional outbox toward the CRM.

Changes are written to ``crm_outbox`` in the SAME transaction as the business
change, then delivered by ``drain``. A CRM outage delays the CRM; it never
loses an update and never blocks a call. Delivery is at-least-once with an
idempotency key, so a retried delivery is harmless on the receiving side.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Protocol

from .db import now_iso, tx

MAX_ATTEMPTS = 5
BASE_BACKOFF_SECONDS = 60


class CRMClient(Protocol):
    def upsert(self, kind: str, idempotency_key: str, payload: dict) -> None: ...


def enqueue(conn: sqlite3.Connection, *, kind: str, key: str, payload: dict) -> None:
    """Caller owns the transaction. Re-enqueueing the same key is a no-op."""
    ts = now_iso()
    conn.execute("INSERT OR IGNORE INTO crm_outbox (idempotency_key, kind, payload, next_attempt_at, created_at)"
                 " VALUES (?, ?, ?, ?, ?)", (key, kind, json.dumps(payload, sort_keys=True), ts, ts))


def drain(conn: sqlite3.Connection, client: CRMClient, *, now: datetime | None = None,
          limit: int = 200) -> dict:
    now = now or datetime.now(timezone.utc)
    stamp = now.replace(microsecond=0).isoformat()
    stats = {"sent": 0, "retry": 0, "dead": 0}
    due = conn.execute("SELECT * FROM crm_outbox WHERE status = 'PENDING' AND next_attempt_at <= ?"
                       " ORDER BY id LIMIT ?", (stamp, limit)).fetchall()
    for msg in due:
        try:
            client.upsert(msg["kind"], msg["idempotency_key"], json.loads(msg["payload"]))
        except Exception as exc:          # any delivery failure is retried, then dead-lettered
            attempts = msg["attempts"] + 1
            dead = attempts >= MAX_ATTEMPTS
            backoff = timedelta(seconds=BASE_BACKOFF_SECONDS * 2 ** (attempts - 1))
            with tx(conn):
                conn.execute("UPDATE crm_outbox SET attempts = ?, status = ?, next_attempt_at = ?, last_error = ?"
                             " WHERE id = ?",
                             (attempts, "DEAD" if dead else "PENDING",
                              (now + backoff).replace(microsecond=0).isoformat(),
                              f"{type(exc).__name__}: {str(exc)[:200]}", msg["id"]))
            stats["dead" if dead else "retry"] += 1
        else:
            with tx(conn):
                conn.execute("UPDATE crm_outbox SET status = 'SENT', attempts = attempts + 1, sent_at = ?,"
                             " last_error = NULL WHERE id = ?", (stamp, msg["id"]))
            stats["sent"] += 1
    return stats


class JsonlCRM:
    """Local stand-in for a CRM: appends one JSON line per delivery and
    de-duplicates on the idempotency key, exactly as a real upsert would."""

    def __init__(self, path):
        self.path = path

    def _seen(self) -> set[str]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                return {json.loads(line)["idempotency_key"] for line in fh if line.strip()}
        except FileNotFoundError:
            return set()

    def upsert(self, kind: str, idempotency_key: str, payload: dict) -> None:
        if idempotency_key in self._seen():
            return
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"kind": kind, "idempotency_key": idempotency_key, "payload": payload},
                                sort_keys=True) + "\n")
