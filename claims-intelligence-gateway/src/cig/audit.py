"""Append-only audit log with a keyed hash chain (HMAC-SHA256; each entry commits to the previous one).

The key and the latest (seq, hash) "head" live in files outside the database, so editing,
re-hashing or deleting rows - including the newest ones - is detected by `verify_chain`, as long
as the key file is not also compromised. This is tamper evidence for a demo, not a compliance-
grade ledger (which would anchor the head externally). Document text and full identifiers are
never written here - only ids, codes and short summaries.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path

from .db import DB, Tx

GENESIS = "0" * 64
_KEY: bytes = b"unconfigured-audit-key"
_HEAD: Path | None = None


def configure(data_dir: Path) -> None:
    """Load (or create) the audit key and head file for this data directory."""
    global _KEY, _HEAD
    data_dir.mkdir(parents=True, exist_ok=True)
    key = data_dir / "audit.key"
    if not key.exists():
        key.write_bytes(secrets.token_bytes(32))
        os.chmod(key, 0o600)
    _KEY, _HEAD = key.read_bytes(), data_dir / "audit.head"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _digest(prev: str, at: str, actor: str, action: str, subject: str | None, detail: str) -> str:
    msg = "\x1f".join([prev, at, actor, action, subject or "", detail]).encode()
    return hmac.new(_KEY, msg, hashlib.sha256).hexdigest()


def record(conn: DB, actor: str, action: str, subject: str | None = None, **detail) -> None:
    det = json.dumps(detail, sort_keys=True, default=str)
    with Tx(conn) as c:
        row = c.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else GENESIS
        at = now()
        h = _digest(prev, at, actor, action, subject, det)
        seq = c.execute("INSERT INTO audit_log(at, actor, action, subject, detail, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
                        (at, actor, action, subject, det, prev, h)).lastrowid
        if _HEAD is not None:
            _HEAD.write_text(f"{seq} {h}")


def verify_chain(conn: DB) -> tuple[bool, int | None]:
    """(True, None) if intact; otherwise (False, first bad seq) - or (False, -1) if rows were removed from the end."""
    prev, last_seq = GENESIS, 0
    for r in conn.execute("SELECT * FROM audit_log ORDER BY seq"):
        if r["prev_hash"] != prev or r["hash"] != _digest(prev, r["at"], r["actor"], r["action"], r["subject"], r["detail"]):
            return False, r["seq"]
        prev, last_seq = r["hash"], r["seq"]
    if _HEAD is not None and _HEAD.exists():
        seq, _, h = _HEAD.read_text().partition(" ")
        if int(seq) != last_seq or h != prev:
            return False, -1
    return True, None
