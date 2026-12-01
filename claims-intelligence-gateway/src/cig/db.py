"""SQLite storage for the gateway (the simulated claims system has its own database file)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    source TEXT NOT NULL,                 -- 'sample' or 'upload'
    received_at TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    original_text TEXT NOT NULL,          -- kept locally for the record; never sent anywhere
    masked_text TEXT NOT NULL,            -- what the model, the UI and logs see
    redactions TEXT NOT NULL,             -- JSON counts
    status TEXT NOT NULL                  -- queued | processing | ready | failed
);
CREATE TABLE IF NOT EXISTS extractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(id),
    created_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT,
    is_live INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT,
    attempts TEXT NOT NULL,               -- JSON list of attempts with raw model output
    result TEXT                           -- JSON NormalizedExtraction
);
CREATE TABLE IF NOT EXISTS work_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL UNIQUE REFERENCES documents(id),
    claim_number TEXT,
    matched_claim TEXT,
    document_type TEXT,
    status TEXT NOT NULL,                 -- pending_review | needs_info | approved | rejected
    version INTEGER NOT NULL DEFAULT 1,
    issues TEXT NOT NULL,                 -- JSON list of ValidationIssue
    injection_findings TEXT NOT NULL,     -- JSON list
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL REFERENCES work_items(id),
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL REFERENCES work_items(id),
    decision TEXT NOT NULL,               -- approve | reject | request_info
    actor TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    reason TEXT,
    overrides TEXT NOT NULL,              -- JSON {issue_code: reason}
    request_text TEXT,
    version INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL UNIQUE REFERENCES work_items(id),  -- one downstream posting per item
    idempotency_key TEXT NOT NULL UNIQUE,
    claim_number TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,                 -- pending | sending | delivered | retry | dead
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error TEXT,
    transaction_id TEXT,
    receipt TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    subject TEXT,
    detail TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS reference_fts USING fts5(section_id, title, body, source, tokenize='porter');
"""

_lock = threading.RLock()


class Result:
    """Fully materialised result, so no cursor is shared across threads after the lock is released."""

    def __init__(self, cur: sqlite3.Cursor):
        self._rows = cur.fetchall() if cur.description else []
        self.lastrowid = cur.lastrowid
        self.rowcount = cur.rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class DB:
    """One SQLite connection shared by the web threadpool, the extraction worker and the outbox
    dispatcher. Every statement and every transaction holds the same re-entrant lock, so a reader
    never sees another thread's uncommitted transaction and no write lands inside someone else's."""

    def __init__(self, conn: sqlite3.Connection):
        self.raw = conn

    def execute(self, sql: str, params=()) -> Result:
        with _lock:
            return Result(self.raw.execute(sql, params))

    def executemany(self, sql: str, seq) -> Result:
        with _lock:
            return Result(self.raw.executemany(sql, seq))


def connect(path: Path | str) -> DB:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return DB(conn)


class Tx:
    """Serialised write transaction (holds the connection lock until commit or rollback)."""

    def __init__(self, db: DB):
        self.db = db

    def __enter__(self) -> DB:
        _lock.acquire()
        try:
            self.db.raw.execute("BEGIN IMMEDIATE")
        except Exception:
            _lock.release()
            raise
        return self.db

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db.raw.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            _lock.release()
        return False
