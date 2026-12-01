"""SQLite storage: schema, connections, audit trail, small helpers.

One file, plain SQL. Every write path goes through `tx()` so a request either
commits completely or not at all.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  origin TEXT NOT NULL,
  review_status TEXT NOT NULL DEFAULT 'needs_review',   -- needs_review | approved
  approval_version INTEGER NOT NULL DEFAULT 0,
  approved_by TEXT, approved_at TEXT, approval_note TEXT
);
-- Original inbound payloads, stored verbatim and never updated.
CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  source_system TEXT NOT NULL,
  source_record_id TEXT NOT NULL,
  format TEXT NOT NULL,
  received_at TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  UNIQUE (source_system, source_record_id, content_hash)
);
-- Append-only facts. The "current" value of a field is computed, never overwritten.
CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  field TEXT NOT NULL,
  state TEXT NOT NULL,              -- known | unknown
  value_json TEXT,
  source_kind TEXT NOT NULL,        -- form | sim_carrier_a | sim_carrier_b | interview | demo_setup | reviewer
  source_ref TEXT NOT NULL,         -- source record / session id / reviewer id
  origin_ref TEXT,                  -- submission id or event id that carried it
  observed_seq INTEGER NOT NULL DEFAULT 0,
  observed_at TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  recorded_by TEXT NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  note TEXT
);
CREATE INDEX IF NOT EXISTS facts_claim ON facts(claim_id, field);
CREATE TABLE IF NOT EXISTS discrepancies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  field TEXT NOT NULL,
  signature TEXT NOT NULL,          -- the set of conflicting fact ids
  status TEXT NOT NULL DEFAULT 'open',
  opened_at TEXT NOT NULL,
  resolved_at TEXT, resolved_by TEXT, resolution_fact_id INTEGER,
  UNIQUE (claim_id, field, signature)
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  task_key TEXT NOT NULL,
  title TEXT NOT NULL,
  detail TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL,
  closed_at TEXT, closed_by TEXT,
  UNIQUE (claim_id, task_key)
);
CREATE TABLE IF NOT EXISTS policy_lookups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  at TEXT NOT NULL,
  outcome TEXT NOT NULL,            -- match_found | no_match_returned | unavailable | not_attempted
  query_json TEXT NOT NULL,
  result_json TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  claim_id TEXT,
  session_id TEXT,
  actor TEXT NOT NULL,
  kind TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS audit_claim ON audit(claim_id);
CREATE TABLE IF NOT EXISTS reviewer_sessions (
  token TEXT PRIMARY KEY,
  reviewer_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
  id TEXT PRIMARY KEY,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  idempotency_key TEXT NOT NULL UNIQUE,
  approval_version INTEGER NOT NULL,
  approved_by TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL,             -- pending | in_progress | retry_scheduled | delivered | failed_exhausted | failed_rejected
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL,
  next_attempt_at TEXT NOT NULL,
  receipt_json TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS delivery_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  delivery_id TEXT NOT NULL REFERENCES deliveries(id),
  attempt_no INTEGER NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  outcome TEXT,
  http_status INTEGER,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  claim_id TEXT NOT NULL REFERENCES claims(id),
  state TEXT NOT NULL,
  question_id TEXT,
  pending_json TEXT NOT NULL DEFAULT '{}',
  counters_json TEXT NOT NULL DEFAULT '{}',
  last_seq INTEGER NOT NULL DEFAULT 0,
  retain_audio INTEGER NOT NULL DEFAULT 0,
  last_action_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  claimant_seen_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  turn_seq INTEGER NOT NULL,
  event_type TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  envelope_json TEXT NOT NULL,
  received_at TEXT NOT NULL,
  result_json TEXT
);
CREATE TABLE IF NOT EXISTS turns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  seq INTEGER NOT NULL,
  speaker TEXT NOT NULL,            -- system | caller
  text TEXT NOT NULL,
  at TEXT NOT NULL,
  event_id TEXT,
  meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS escalations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  claim_id TEXT NOT NULL,
  reason_code TEXT NOT NULL,
  category TEXT NOT NULL,
  priority TEXT NOT NULL,           -- review | urgent | emergency
  status TEXT NOT NULL DEFAULT 'open',   -- open | dispositioned
  rule_version TEXT NOT NULL,
  raised_at TEXT NOT NULL,
  event_id TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  disposition TEXT, disposition_note TEXT, disposition_by TEXT, disposition_at TEXT,
  UNIQUE (session_id, reason_code)
);
CREATE TABLE IF NOT EXISTS handoffs (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  claim_id TEXT NOT NULL,
  status TEXT NOT NULL,             -- requested | waiting | accepted | active | completed | failed | timed_out
  priority TEXT NOT NULL,
  reason TEXT NOT NULL,
  requested_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  accepted_by TEXT, accepted_at TEXT,
  closed_at TEXT, outcome_note TEXT
);
-- At most one open handoff per interview session: duplicate requests collapse.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_handoff ON handoffs(session_id)
  WHERE status IN ('requested','waiting','accepted','active');
CREATE TABLE IF NOT EXISTS handoff_transitions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  handoff_id TEXT NOT NULL REFERENCES handoffs(id),
  at TEXT NOT NULL,
  from_status TEXT, to_status TEXT NOT NULL,
  actor TEXT NOT NULL,
  note TEXT
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  handoff_id TEXT NOT NULL REFERENCES handoffs(id),
  session_id TEXT NOT NULL,
  sender TEXT NOT NULL,             -- staff | claimant | system
  sender_id TEXT,
  text TEXT NOT NULL,
  at TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return utcnow().isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = self.connect()
        try:
            c.executescript(SCHEMA)      # idempotent: CREATE ... IF NOT EXISTS
        finally:
            c.close()

    def connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction. BEGIN IMMEDIATE serialises writers."""
        c = self.connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        finally:
            c.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        c = self.connect()
        try:
            yield c
        finally:
            c.close()


def audit(c: sqlite3.Connection, kind: str, actor: str, *, claim_id: str | None = None,
          session_id: str | None = None, **detail: Any) -> None:
    c.execute(
        "INSERT INTO audit(at, claim_id, session_id, actor, kind, detail_json) VALUES (?,?,?,?,?,?)",
        (now_iso(), claim_id, session_id, actor, kind, json.dumps(detail, default=str)),
    )


def upsert_task(c: sqlite3.Connection, claim_id: str, task_key: str, title: str, detail: str = "") -> bool:
    """Create an administrative task once. Returns True when newly created."""
    cur = c.execute(
        "INSERT OR IGNORE INTO tasks(claim_id, task_key, title, detail, created_at) VALUES (?,?,?,?,?)",
        (claim_id, task_key, title, detail, now_iso()),
    )
    return cur.rowcount == 1


def rows(c: sqlite3.Connection, sql: str, *args: Any) -> list[dict]:
    return [dict(r) for r in c.execute(sql, args).fetchall()]


def row(c: sqlite3.Connection, sql: str, *args: Any) -> dict | None:
    r = c.execute(sql, args).fetchone()
    return dict(r) if r else None
