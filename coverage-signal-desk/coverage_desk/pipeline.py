"""Ingest -> resolve -> derive, plus the run ledger every job goes through.

Input layout (``data_dir``)::

    northbridge/*.csv                 licence publications (ORIGINAL_DATE)
    eastmere/snapshot_YYYY-MM-DD.csv  active-licence snapshots (DIFF_DETECTED)
    coverage/policies*.csv            proof-of-coverage filings
    coverage/exemptions*.csv          officer exemption filings
    do_not_contact.csv                phone numbers that must never be called
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from . import identity
from . import normalize as nz
from .adapters import coverage_registry, eastmere, northbridge
from .db import now_iso, tx
from .ledger import suppress
from .models import AdapterReport, CoverageRecord, LicenseEvent

SNAPSHOT_RE = re.compile(r"snapshot_(\d{4}-\d{2}-\d{2})\.csv$")
STALE_RUN = timedelta(hours=2)


class AlreadyRunning(RuntimeError):
    pass


# --------------------------------------------------------------------------- run ledger
@contextmanager
def run_guard(conn: sqlite3.Connection, kind: str) -> Iterator[dict]:
    """Exactly one running job per kind (partial unique index). Every run leaves
    a row with its stats or its error; a crashed run is expired, not ignored."""
    cutoff = (datetime.now(timezone.utc) - STALE_RUN).replace(microsecond=0).isoformat()
    with tx(conn):
        conn.execute("UPDATE pipeline_run SET finished_at = ?, ok = 0, error = 'abandoned (stale lock expired)'"
                     " WHERE kind = ? AND finished_at IS NULL AND started_at < ?", (now_iso(), kind, cutoff))
        try:
            run_id = conn.execute("INSERT INTO pipeline_run (kind, started_at) VALUES (?, ?)",
                                  (kind, now_iso())).lastrowid
        except sqlite3.IntegrityError:
            raise AlreadyRunning(f"a {kind} run is already in progress") from None
    stats: dict = {"run_id": run_id}
    try:
        yield stats
    except BaseException as exc:
        with tx(conn):
            conn.execute("UPDATE pipeline_run SET finished_at = ?, ok = 0, stats = ?, error = ? WHERE id = ?",
                         (now_iso(), json.dumps(stats, default=str), f"{type(exc).__name__}: {exc}"[:500], run_id))
        raise
    else:
        with tx(conn):
            conn.execute("UPDATE pipeline_run SET finished_at = ?, ok = 1, stats = ? WHERE id = ?",
                         (now_iso(), json.dumps(stats, default=str), run_id))


# --------------------------------------------------------------------------- helpers
def _register_file(conn, path: Path, kind: str, jurisdiction: str | None, snapshot_date: str | None):
    """Content-addressed: returns None when this exact file was already ingested."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if conn.execute("SELECT 1 FROM source_file WHERE sha256 = ?", (digest,)).fetchone():
        return None
    return conn.execute("INSERT INTO source_file (jurisdiction, kind, filename, sha256, snapshot_date, ingested_at)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (jurisdiction, kind, path.name, digest, snapshot_date, now_iso())).lastrowid


def _record(conn, file_id: int, row_number: int, payload: dict) -> int:
    return conn.execute("INSERT INTO source_record (source_file_id, row_number, payload) VALUES (?, ?, ?)",
                        (file_id, row_number, json.dumps(payload, sort_keys=True))).lastrowid


def _store_event(conn, ev: LicenseEvent, record_id: int, stats: dict) -> None:
    res = identity.resolve(conn, ev, source=f"license:{ev.jurisdiction}")
    stats[f"identity_{res.action.lower()}"] = stats.get(f"identity_{res.action.lower()}", 0) + 1
    dedupe = nz.credential(ev.jurisdiction, ev.license_type, ev.license_no)
    conn.execute(
        "INSERT INTO regulatory_event (dedupe_key, canonical_id, pending_review_id, source_record_id, jurisdiction,"
        " license_type, license_no, trade, freshness, event_date, first_seen_date, observed_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(dedupe_key) DO UPDATE SET"
        "   source_record_id = excluded.source_record_id,"
        "   event_date = COALESCE(excluded.event_date, regulatory_event.event_date),"
        "   canonical_id = COALESCE(regulatory_event.canonical_id, excluded.canonical_id),"
        "   pending_review_id = CASE WHEN regulatory_event.canonical_id IS NULL"
        "                            THEN excluded.pending_review_id ELSE NULL END",
        (dedupe, res.canonical_id, res.review_id, record_id, ev.jurisdiction, ev.license_type, ev.license_no,
         ev.trade, ev.freshness, ev.event_date, ev.first_seen_date, now_iso()))


def _store_coverage(conn, rec: CoverageRecord, record_id: int, stats: dict) -> None:
    res = identity.resolve(conn, rec, source=f"coverage:{rec.kind.lower()}", create=False)
    stats[f"coverage_{res.action.lower()}"] = stats.get(f"coverage_{res.action.lower()}", 0) + 1
    conn.execute(
        "INSERT INTO coverage_fact (dedupe_key, canonical_id, source_record_id, kind, reference, carrier,"
        " effective_date, expiration_date, cancellation_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(dedupe_key) DO UPDATE SET"
        "   canonical_id = COALESCE(coverage_fact.canonical_id, excluded.canonical_id),"
        "   source_record_id = excluded.source_record_id, carrier = excluded.carrier,"
        "   effective_date = excluded.effective_date, expiration_date = excluded.expiration_date,"
        "   cancellation_date = excluded.cancellation_date",
        (rec.ref, res.canonical_id, record_id, rec.kind, rec.reference, rec.carrier, rec.effective_date,
         rec.expiration_date, rec.cancellation_date))


def relink_unmatched_coverage(conn, stats: dict) -> None:
    """Coverage filed before the licence appeared is matched on a later run."""
    rows = conn.execute("SELECT f.id, f.kind, r.payload, r.row_number FROM coverage_fact f"
                        " JOIN source_record r ON r.id = f.source_record_id WHERE f.canonical_id IS NULL").fetchall()
    for row in rows:
        p = json.loads(row["payload"])
        rec = CoverageRecord(kind=row["kind"], reference="", employer_name=p.get("employer_name") or p.get("entity_name", ""),
                             effective_date="", expiration_date="", fein=p.get("fein"), entity_id=p.get("entity_id") or None,
                             phone=p.get("phone"), street=p.get("street"), city=p.get("city"), postal=p.get("postal"))
        res = identity.resolve(conn, rec, source="coverage:relink", create=False)
        if res.action == "MATCHED":
            conn.execute("UPDATE coverage_fact SET canonical_id = ? WHERE id = ?", (res.canonical_id, row["id"]))
            stats["coverage_relinked"] = stats.get("coverage_relinked", 0) + 1


# --------------------------------------------------------------------------- ingest
def ingest(conn: sqlite3.Connection, data_dir: Path, cfg) -> dict:
    data_dir = Path(data_dir)
    stats: dict = {"files_new": 0, "files_skipped_identical": 0, "adapters": []}

    for path in sorted((data_dir / "northbridge").glob("*.csv")):
        with tx(conn):
            file_id = _register_file(conn, path, "license", northbridge.CODE, None)
            if file_id is None:
                stats["files_skipped_identical"] += 1
                continue
            stats["files_new"] += 1
            report = AdapterReport(f"northbridge/{path.name}")
            for ev in northbridge.parse(path, cfg, report):
                _store_event(conn, ev, _record(conn, file_id, ev.row_number, ev.payload), stats)
            stats["adapters"].append(report.as_dict())

    snapshots = sorted((m.group(1), p) for p in (data_dir / "eastmere").glob("snapshot_*.csv")
                       if (m := SNAPSHOT_RE.search(p.name)))
    for snap_date, path in snapshots:
        with tx(conn):
            file_id = _register_file(conn, path, "license_snapshot", eastmere.CODE, snap_date)
            if file_id is None:
                stats["files_skipped_identical"] += 1
                continue
            stats["files_new"] += 1
            baseline = conn.execute("SELECT 1 FROM license_seen WHERE jurisdiction = ? LIMIT 1",
                                    (eastmere.CODE,)).fetchone() is None
            report = AdapterReport(f"eastmere/{path.name}" + (" (baseline)" if baseline else ""))
            for n, row, lic_type, lic_no in eastmere.rows(path, cfg, report):
                seen = conn.execute("INSERT OR IGNORE INTO license_seen VALUES (?, ?, ?, ?, ?)",
                                    (eastmere.CODE, lic_type, lic_no, snap_date, int(baseline))).rowcount
                if not seen:
                    report.reject("already_in_earlier_snapshot")
                    continue
                if baseline:
                    report.reject("baseline_existing_licence")
                    continue
                report.kept += 1
                ev = eastmere.to_event(n, row, lic_type, lic_no, snap_date, cfg)
                _store_event(conn, ev, _record(conn, file_id, n, row), stats)
            stats["adapters"].append(report.as_dict())

    for pattern, parser in (("policies*.csv", coverage_registry.parse_policies),
                            ("exemptions*.csv", coverage_registry.parse_exemptions)):
        for path in sorted((data_dir / "coverage").glob(pattern)):
            with tx(conn):
                file_id = _register_file(conn, path, "coverage", None, None)
                if file_id is None:
                    stats["files_skipped_identical"] += 1
                    continue
                stats["files_new"] += 1
                report = AdapterReport(f"coverage/{path.name}")
                for rec in parser(path, report):
                    _store_coverage(conn, rec, _record(conn, file_id, rec.row_number, rec.payload), stats)
                stats["adapters"].append(report.as_dict())

    with tx(conn):
        relink_unmatched_coverage(conn, stats)

    dnc = data_dir / "do_not_contact.csv"
    if dnc.exists():
        with tx(conn):
            with dnc.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    phone = nz.phone_e164(row.get("phone"))
                    if phone:
                        suppress(conn, phone=phone, reason=row.get("reason") or "do-not-contact list",
                                 source="do_not_contact.csv")
    return stats
