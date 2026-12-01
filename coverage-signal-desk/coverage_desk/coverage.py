"""Workers' compensation coverage status of a business on a given date.

This is the claims-desk question "was there coverage in force on the date of
loss?" asked prospectively, every morning, for every newly licensed employer.

Statuses
--------
COVERED               a policy is in force on ``as_of`` (not cancelled before it)
EXEMPT_OFFICERS_ONLY  no policy, but a valid construction-officer exemption.
                      An exemption covers the named officers only - any
                      employee on the payroll still needs a policy. Verify.
LAPSED                no policy in force, but one ended or was cancelled within
                      ``recent_lapse_days`` (non-payment cancellations are the
                      classic gap behind an uninsured-subcontractor claim)
NO_RECORD             nothing on file
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta


@dataclass(frozen=True)
class CoverageStatus:
    code: str
    detail: str
    evidence: tuple[int, ...] = field(default_factory=tuple)   # coverage_fact ids


def _end(fact) -> str:
    """The day coverage stops: the earlier of expiration and cancellation."""
    cancel = fact["cancellation_date"]
    return min(fact["expiration_date"], cancel) if cancel else fact["expiration_date"]


def status_for(conn: sqlite3.Connection, canonical_id: int, as_of: date, cfg) -> CoverageStatus:
    day = as_of.isoformat()
    facts = conn.execute(
        "SELECT * FROM coverage_fact WHERE canonical_id = ? ORDER BY effective_date, id",
        (canonical_id,)).fetchall()
    policies = [f for f in facts if f["kind"] == "POLICY"]
    exemptions = [f for f in facts if f["kind"] == "EXEMPTION"]

    in_force = [p for p in policies if p["effective_date"] <= day < _end(p)]
    if in_force:
        p = in_force[-1]
        return CoverageStatus("COVERED", f"policy {p['reference']} ({p['carrier'] or 'carrier n/a'})"
                                         f" in force until {_end(p)}", tuple(f["id"] for f in in_force))

    valid_exempt = [e for e in exemptions if e["effective_date"] <= day < _end(e)]
    if valid_exempt:
        e = valid_exempt[-1]
        return CoverageStatus("EXEMPT_OFFICERS_ONLY",
                              f"officer exemption {e['reference']} until {_end(e)}; employees not covered",
                              (e["id"],))

    lapse_floor = (as_of - timedelta(days=cfg.coverage["recent_lapse_days"])).isoformat()
    ended = [p for p in policies if lapse_floor <= _end(p) <= day]
    if ended:
        p = max(ended, key=_end)
        how = "cancelled" if p["cancellation_date"] and p["cancellation_date"] < p["expiration_date"] else "expired"
        return CoverageStatus("LAPSED", f"policy {p['reference']} {how} {_end(p)}; no replacement on file",
                              (p["id"],))

    return CoverageStatus("NO_RECORD", "no policy or exemption on file")
