"""Human handoff between the claimant demo and the staff view.

States: requested -> waiting -> accepted -> active -> completed
                         \\-> timed_out      \\-> failed
A handoff is only ever "completed" by a staff member closing a conversation
they actually joined. An attempt nobody accepted ends as timed_out and leaves
an open task. The channel is a local text chat; no telephone is involved.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from ..db import audit, new_id, now_iso, row, rows, upsert_task, utcnow
from ..settings import Settings
from ..workbench.claims import Conflict, NotFound
from . import flow

OPEN = ("requested", "waiting", "accepted", "active")
RANK = {"review": 1, "urgent": 2, "emergency": 3}


def _move(c: sqlite3.Connection, h: dict, to: str, actor: str, note: str = "") -> None:
    ts = now_iso()
    c.execute("UPDATE handoffs SET status=?, updated_at=?, closed_at=CASE WHEN ? IN ('completed','failed','timed_out')"
              " THEN ? ELSE closed_at END WHERE id=?", (to, ts, to, ts, h["id"]))
    c.execute("INSERT INTO handoff_transitions(handoff_id, at, from_status, to_status, actor, note) VALUES (?,?,?,?,?,?)",
              (h["id"], ts, h["status"], to, actor, note))
    audit(c, f"handoff_{to}", actor, claim_id=h["claim_id"], session_id=h["session_id"], handoff_id=h["id"], note=note)
    h["status"] = to


def system_message(c: sqlite3.Connection, h: dict, text: str) -> None:
    c.execute("INSERT INTO messages(handoff_id, session_id, sender, text, at) VALUES (?,?,?,?,?)",
              (h["id"], h["session_id"], "system", text, now_iso()))


def current(c: sqlite3.Connection, session_id: str) -> dict | None:
    return row(c, "SELECT * FROM handoffs WHERE session_id=? ORDER BY requested_at DESC, rowid DESC LIMIT 1", session_id)


def request(c: sqlite3.Connection, session_id: str, claim_id: str, priority: str, reason: str) -> tuple[dict, bool]:
    """Ask for a person. A second request while one is open returns the open one."""
    h = row(c, f"SELECT * FROM handoffs WHERE session_id=? AND status IN {OPEN}", session_id)
    if h:
        if RANK.get(priority, 0) > RANK.get(h["priority"], 0):
            c.execute("UPDATE handoffs SET priority=?, reason=? WHERE id=?", (priority, reason, h["id"]))
            audit(c, "handoff_priority_raised", "system", claim_id=claim_id, session_id=session_id,
                  handoff_id=h["id"], priority=priority, reason=reason)
            h.update(priority=priority, reason=reason)
        return h, False
    ts = now_iso()
    h = {"id": new_id("HO"), "session_id": session_id, "claim_id": claim_id, "status": None, "priority": priority,
         "reason": reason, "requested_at": ts}
    c.execute("INSERT INTO handoffs(id, session_id, claim_id, status, priority, reason, requested_at, updated_at)"
              " VALUES (?,?,?,?,?,?,?,?)", (h["id"], session_id, claim_id, "requested", priority, reason, ts, ts))
    _move(c, h, "requested", "system", reason)
    _move(c, h, "waiting", "system", "placed in the staff queue")
    return h, True


def accept(c: sqlite3.Connection, handoff_id: str, reviewer: str) -> dict:
    h = row(c, "SELECT * FROM handoffs WHERE id=?", handoff_id)
    if not h:
        raise NotFound(f"handoff {handoff_id} not found")
    if h["status"] != "waiting":
        raise Conflict(f"handoff is {h['status']}" + (f" (accepted by {h['accepted_by']})" if h["accepted_by"] else "")
                       + "; only a waiting handoff can be accepted")
    c.execute("UPDATE handoffs SET accepted_by=?, accepted_at=? WHERE id=?", (reviewer, now_iso(), handoff_id))
    _move(c, h, "accepted", reviewer)
    system_message(c, h, f"Staff member {reviewer} has accepted and is joining the chat.")
    return h


def post_message(c: sqlite3.Connection, h: dict, sender: str, sender_id: str | None, text: str) -> None:
    if h["status"] not in ("accepted", "active"):
        raise Conflict(f"chat is not open: handoff is {h['status']}")
    if sender == "staff" and h["accepted_by"] != sender_id:
        raise Conflict(f"handoff belongs to {h['accepted_by']}")
    c.execute("INSERT INTO messages(handoff_id, session_id, sender, sender_id, text, at) VALUES (?,?,?,?,?,?)",
              (h["id"], h["session_id"], sender, sender_id, text.strip()[:2000], now_iso()))
    if sender == "staff" and h["status"] == "accepted":
        _move(c, h, "active", sender_id, "first staff message delivered")


def complete(c: sqlite3.Connection, handoff_id: str, reviewer: str, note: str) -> dict:
    h = row(c, "SELECT * FROM handoffs WHERE id=?", handoff_id)
    if not h:
        raise NotFound(f"handoff {handoff_id} not found")
    if h["status"] != "active":
        raise Conflict(f"handoff is {h['status']}; only an active conversation (staff has spoken with the caller) can be completed")
    if h["accepted_by"] != reviewer:
        raise Conflict(f"handoff belongs to {h['accepted_by']}")
    c.execute("UPDATE handoffs SET outcome_note=? WHERE id=?", (note, handoff_id))
    _move(c, h, "completed", reviewer, note)
    system_message(c, h, "The staff member has ended this chat.")
    return h


def sweep(c: sqlite3.Connection, settings: Settings, now: datetime | None = None) -> list[tuple[str, str]]:
    """Time out handoffs nobody accepted, and fail handoffs whose caller has gone."""
    now = now or utcnow()
    changed = []
    for h in rows(c, f"SELECT h.*, s.claimant_seen_at FROM handoffs h JOIN sessions s ON s.id=h.session_id"
                     f" WHERE h.status IN {OPEN}"):
        seen = datetime.fromisoformat(h["claimant_seen_at"]) if h["claimant_seen_at"] else None
        if seen and now - seen > timedelta(seconds=settings.claimant_disconnect_s):
            _move(c, h, "failed", "system", "caller's browser session stopped responding (disconnected)")
            upsert_task(c, h["claim_id"], f"handoff:{h['id']}", "Handoff failed: caller disconnected - follow up",
                        f"Reason for handoff: {h['reason']}. The escalation remains open. Nothing has been scheduled.")
            changed.append((h["id"], "failed"))
        elif h["status"] == "waiting" and now - datetime.fromisoformat(h["requested_at"]) > timedelta(
                seconds=settings.handoff_accept_timeout_s):
            _move(c, h, "timed_out", "system", f"no staff member accepted within {settings.handoff_accept_timeout_s:.0f}s")
            system_message(c, h, "No staff member was available. This request is saved as an open task. Nothing has been scheduled.")
            upsert_task(c, h["claim_id"], f"handoff:{h['id']}", "Handoff not answered - unresolved, follow up",
                        f"Reason for handoff: {h['reason']}. No staff member accepted. The escalation remains open. "
                        "No callback has been scheduled by the system.")
            sess = row(c, "SELECT state, last_seq FROM sessions WHERE id=?", h["session_id"])
            if sess["state"] == "paused_escalated":      # an emergency instruction is never replaced
                action = {"action": "wait_for_human", "question_id": None, "prompt_text": flow.HANDOFF_UNAVAILABLE,
                          "expects": "none", "audio_ref": None}
                c.execute("UPDATE sessions SET last_action_json=?, updated_at=? WHERE id=?",
                          (json.dumps(action), now_iso(), h["session_id"]))
                c.execute("INSERT INTO turns(session_id, seq, speaker, text, at) VALUES (?,?,?,?,?)",
                          (h["session_id"], sess["last_seq"], "system", flow.HANDOFF_UNAVAILABLE, now_iso()))
            changed.append((h["id"], "timed_out"))
    return changed
