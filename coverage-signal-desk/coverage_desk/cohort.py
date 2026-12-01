"""Daily work queue ("cohort").

* One cohort per weekday, built once and then frozen. Rebuilding the same day
  returns the frozen cohort - a replayed orchestration run changes nothing.
* Target 15, hard max 20 (also enforced by a trigger). A short day is NEVER
  padded with weaker leads to hit a number.
* Unworked items carry forward as the same work item and compete on score.
* Every exclusion is counted by reason, so an empty day explains itself.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import coverage, scoring
from .db import now_iso, tx


@dataclass
class Candidate:
    canonical_id: int
    display_name: str
    phone: str
    trade: str
    coverage_code: str
    coverage_detail: str
    anchor_date: date
    event_age_days: int | None
    expires_on: date
    score: int
    reasons: list[tuple[int, str]]
    work_item_id: int | None = None      # existing item when carried forward
    carried: bool = False


@dataclass
class CohortResult:
    cohort_date: date
    entries: list[Candidate]
    target: int
    already_frozen: bool = False
    exclusions: dict[str, int] = field(default_factory=dict)

    @property
    def short_reason(self) -> str | None:
        if len(self.entries) >= self.target:
            return None
        return f"{len(self.entries)} of {self.target}: not padded - only qualified businesses are listed"


def _check_weekday(d: date) -> None:
    if d.weekday() >= 5:
        raise ValueError(f"{d} is a weekend; cohorts are built for weekdays only")


def _suppressed(conn: sqlite3.Connection, cid: int, phone: str | None) -> bool:
    return conn.execute(
        "SELECT 1 FROM suppression WHERE (kind = 'canonical' AND value = ?) OR (kind = 'phone' AND value = ?)",
        (str(cid), phone or "")).fetchone() is not None


def candidates(conn: sqlite3.Connection, cohort_date: date, cfg) -> tuple[list[Candidate], Counter]:
    excluded: Counter = Counter()
    grace = cfg.coverage["filing_grace_days"]
    out: list[Candidate] = []

    businesses = conn.execute(
        "SELECT DISTINCT b.* FROM canonical_business b JOIN regulatory_event e ON e.canonical_id = b.id"
        " ORDER BY b.id").fetchall()
    for b in businesses:
        cid = b["id"]
        if b["status"] != "ACTIVE":
            excluded[f"status_{b['status'].lower()}"] += 1
            continue
        item = conn.execute("SELECT * FROM work_item WHERE canonical_id = ? AND kind = 'NEW'", (cid,)).fetchone()
        if item is not None and item["status"] != "OPEN":
            excluded[f"work_item_{item['status'].lower()}"] += 1
            continue
        if item is not None and item["expires_on"] < cohort_date.isoformat():
            excluded["work_item_expired"] += 1
            continue

        events = conn.execute("SELECT * FROM regulatory_event WHERE canonical_id = ?", (cid,)).fetchall()
        live = []
        for e in events:
            window = cfg.jurisdiction(e["jurisdiction"])["eligibility_window_days"]
            anchor = date.fromisoformat(e["event_date"] or e["first_seen_date"])
            age = (cohort_date - anchor).days
            if 0 <= age <= window:
                live.append((age, anchor, window, e))
        if not live and item is None:
            excluded["outside_eligibility_window"] += 1
            continue
        if not live:   # carried item whose events have since aged out is still valid until expires_on
            live = [((cohort_date - date.fromisoformat(e["event_date"] or e["first_seen_date"])).days,
                     date.fromisoformat(e["event_date"] or e["first_seen_date"]),
                     cfg.jurisdiction(e["jurisdiction"])["eligibility_window_days"], e) for e in events]
        age, anchor, window, newest = min(live, key=lambda x: (x[0], x[3]["id"]))

        if not b["phone_e164"]:
            excluded["no_phone_reachability_gate"] += 1
            continue
        if _suppressed(conn, cid, b["phone_e164"]):
            excluded["suppressed_do_not_contact"] += 1
            continue

        status = coverage.status_for(conn, cid, cohort_date, cfg)
        if status.code == "COVERED":
            excluded["coverage_in_force"] += 1
            continue
        if status.code == "NO_RECORD" and age < grace:
            excluded["within_filing_grace"] += 1
            continue

        known_date = newest["freshness"] == "ORIGINAL_DATE"
        s = scoring.score(coverage_code=status.code, trade=newest["trade"],
                          event_age_days=age if known_date else None,
                          credential_count=len(events), cfg=cfg)
        out.append(Candidate(
            canonical_id=cid, display_name=b["display_name"], phone=b["phone_e164"], trade=newest["trade"],
            coverage_code=status.code, coverage_detail=status.detail, anchor_date=anchor,
            event_age_days=age, expires_on=anchor + timedelta(days=window), score=s.score, reasons=s.reasons,
            work_item_id=item["id"] if item is not None else None, carried=item is not None))

    out.sort(key=lambda c: (-c.score, c.event_age_days if c.event_age_days is not None else 999, c.canonical_id))
    return out, excluded


def load(conn: sqlite3.Connection, cohort_date: date) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT ce.rank, ce.carried, w.id AS work_item_id, w.score, w.reasons, w.coverage_status,"
        "       b.id AS canonical_id, b.display_name, b.phone_e164, b.city, b.status"
        "  FROM cohort_entry ce JOIN work_item w ON w.id = ce.work_item_id"
        "  JOIN canonical_business b ON b.id = ce.canonical_id"
        " WHERE ce.cohort_date = ? ORDER BY ce.rank", (cohort_date.isoformat(),)).fetchall()


def build(conn: sqlite3.Connection, cohort_date: date, cfg, *, run_id: int | None = None,
          preview: bool = False) -> CohortResult:
    _check_weekday(cohort_date)
    target = cfg.cohort["target"]
    day = cohort_date.isoformat()

    existing = conn.execute("SELECT * FROM cohort WHERE cohort_date = ?", (day,)).fetchone()
    if existing is not None and existing["frozen_at"] is not None:
        return CohortResult(cohort_date, [], target, already_frozen=True)

    ranked, excluded = candidates(conn, cohort_date, cfg)
    chosen = ranked[:target]
    if len(ranked) > target:
        excluded["below_cutoff_today"] += len(ranked) - target
    result = CohortResult(cohort_date, chosen, target, exclusions=dict(sorted(excluded.items())))
    if preview:
        return result

    ts = now_iso()
    with tx(conn):
        conn.execute("UPDATE work_item SET status = 'EXPIRED' WHERE status = 'OPEN' AND expires_on < ?", (day,))
        conn.execute("INSERT INTO cohort (cohort_date, run_id, target, built_at) VALUES (?, ?, ?, ?)",
                     (day, run_id, target, ts))
        for rank, c in enumerate(chosen, start=1):
            if not c.carried:
                c.work_item_id = conn.execute(
                    "INSERT INTO work_item (canonical_id, score, reasons, coverage_status, first_cohort_date,"
                    " expires_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (c.canonical_id, c.score, json.dumps(c.reasons), c.coverage_code, day,
                     c.expires_on.isoformat(), ts)).lastrowid
            conn.execute("INSERT INTO cohort_entry (cohort_date, work_item_id, canonical_id, rank, carried)"
                         " VALUES (?, ?, ?, ?, ?)", (day, c.work_item_id, c.canonical_id, rank, int(c.carried)))
        conn.execute("UPDATE cohort SET size = ?, short_reason = ?, frozen_at = ? WHERE cohort_date = ?",
                     (len(chosen), result.short_reason, ts, day))
    return result
