"""The database itself refuses every state the business rules forbid."""

import sqlite3

import pytest

from coverage_desk import db
from tests.conftest import add_business, event


def _business(conn, status="ACTIVE"):
    cid = conn.execute("INSERT INTO canonical_business (display_name, phone_e164, created_at, updated_at)"
                       " VALUES ('X', '+12015550150', 'now', 'now')").lastrowid
    if status != "ACTIVE":
        conn.execute("UPDATE canonical_business SET status = ? WHERE id = ?", (status, cid))
    return cid


@pytest.mark.parametrize("start, target", [("CONSUMED", "ACTIVE"), ("CONSUMED", "REVIEW_HOLD"),
                                           ("SUPPRESSED", "ACTIVE"), ("SUPPRESSED", "CONSUMED")])
def test_status_ratchet_never_clears(conn, start, target):
    cid = _business(conn, start)
    with pytest.raises(sqlite3.IntegrityError, match="ratchet"):
        conn.execute("UPDATE canonical_business SET status = ? WHERE id = ?", (target, cid))


def test_consumed_may_still_be_suppressed(conn):
    cid = _business(conn, "CONSUMED")
    conn.execute("UPDATE canonical_business SET status = 'SUPPRESSED' WHERE id = ?", (cid,))


def test_aliases_are_append_only(conn):
    cid = add_business(conn, event())
    with pytest.raises(sqlite3.IntegrityError, match="append_only"):
        conn.execute("DELETE FROM canonical_alias WHERE canonical_id = ?", (cid,))


def test_one_alias_names_one_business(conn):
    a, b = _business(conn), _business(conn)
    conn.execute("INSERT INTO canonical_alias (canonical_id, kind, strength, value, source, added_at)"
                 " VALUES (?, 'phone', 'WEAK', '+12015550150', 't', 'now')", (a,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO canonical_alias (canonical_id, kind, strength, value, source, added_at)"
                     " VALUES (?, 'phone', 'WEAK', '+12015550150', 't', 'now')", (b,))


@pytest.mark.parametrize("freshness, event_date, first_seen", [
    ("ORIGINAL_DATE", None, None),                 # an official event needs its official date
    ("ORIGINAL_DATE", "2026-11-01", "2026-11-02"),
    ("DIFF_DETECTED", "2026-11-01", "2026-11-02"),  # a diff can never claim an issue date
    ("DIFF_DETECTED", None, None),
])
def test_no_fabricated_official_dates(conn, freshness, event_date, first_seen):
    cid = add_business(conn, event())
    rid = conn.execute("SELECT id FROM source_record LIMIT 1").fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO regulatory_event (dedupe_key, canonical_id, source_record_id, jurisdiction,"
                     " license_type, license_no, trade, freshness, event_date, first_seen_date, observed_at)"
                     " VALUES ('k', ?, ?, 'NB', 'PC', '1', 'plumbing', ?, ?, ?, 'now')",
                     (cid, rid, freshness, event_date, first_seen))


def _cohort_with_items(conn, n, frozen=False):
    conn.execute("INSERT INTO cohort (cohort_date, target, built_at) VALUES ('2026-11-30', 15, 'now')")
    ids = []
    for k in range(n):
        cid = _business(conn)
        wid = conn.execute("INSERT INTO work_item (canonical_id, score, reasons, coverage_status, first_cohort_date,"
                           " expires_on, created_at) VALUES (?, 1, '[]', 'NO_RECORD', '2026-11-30', '2026-12-30',"
                           " 'now')", (cid,)).lastrowid
        conn.execute("INSERT INTO cohort_entry VALUES ('2026-11-30', ?, ?, ?, 0)", (wid, cid, k + 1))
        ids.append((cid, wid))
    if frozen:
        conn.execute("UPDATE cohort SET frozen_at = 'now' WHERE cohort_date = '2026-11-30'")
    return ids


def test_cohort_hard_max_is_twenty(conn):
    with pytest.raises(sqlite3.IntegrityError, match="hard_max"):
        _cohort_with_items(conn, 21)


def test_frozen_cohort_is_immutable(conn):
    ids = _cohort_with_items(conn, 2, frozen=True)
    cid = _business(conn)
    wid = conn.execute("INSERT INTO work_item (canonical_id, score, reasons, coverage_status, first_cohort_date,"
                       " expires_on, created_at) VALUES (?, 1, '[]', 'NO_RECORD', '2026-11-30', '2026-12-30',"
                       " 'now')", (cid,)).lastrowid
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        conn.execute("INSERT INTO cohort_entry VALUES ('2026-11-30', ?, ?, 3, 0)", (wid, cid))
    with pytest.raises(sqlite3.IntegrityError, match="no_delete"):
        conn.execute("DELETE FROM cohort_entry WHERE work_item_id = ?", (ids[0][1],))
    with pytest.raises(sqlite3.IntegrityError, match="never_unfreezes"):
        conn.execute("UPDATE cohort SET frozen_at = NULL")


def test_one_new_work_item_per_business_ever(conn):
    (cid, _wid), = _cohort_with_items(conn, 1)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO work_item (canonical_id, score, reasons, coverage_status, first_cohort_date,"
                     " expires_on, created_at) VALUES (?, 1, '[]', 'NO_RECORD', '2027-01-04', '2027-02-01', 'now')",
                     (cid,))


def test_one_initial_contact_and_outcome_once(conn):
    (cid, wid), = _cohort_with_items(conn, 1)
    insert = ("INSERT INTO contact_attempt (canonical_id, work_item_id, cohort_date, phone_e164, claimed_by,"
              " claimed_at) VALUES (?, ?, '2026-11-30', '+12015550150', 'a', 'now')")
    aid = conn.execute(insert, (cid, wid)).lastrowid
    assert conn.execute("SELECT status FROM canonical_business WHERE id = ?", (cid,)).fetchone()[0] == "CONSUMED"
    assert conn.execute("SELECT status FROM work_item WHERE id = ?", (wid,)).fetchone()[0] == "WORKED"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, (cid, wid))
    conn.execute("UPDATE contact_attempt SET outcome = 'VOICEMAIL' WHERE id = ?", (aid,))
    with pytest.raises(sqlite3.IntegrityError, match="outcome_once"):
        conn.execute("UPDATE contact_attempt SET outcome = 'QUOTE_REQUESTED' WHERE id = ?", (aid,))


def test_attempt_on_non_callable_business_is_refused(conn):
    (cid, wid), = _cohort_with_items(conn, 1)
    conn.execute("UPDATE canonical_business SET status = 'REVIEW_HOLD' WHERE id = ?", (cid,))
    with pytest.raises(sqlite3.IntegrityError, match="callable"):
        conn.execute("INSERT INTO contact_attempt (canonical_id, work_item_id, cohort_date, phone_e164, claimed_by,"
                     " claimed_at) VALUES (?, ?, '2026-11-30', '+12015550150', 'a', 'now')", (cid, wid))


def test_one_running_job_per_kind(conn):
    conn.execute("INSERT INTO pipeline_run (kind, started_at) VALUES ('ingest', 'now')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO pipeline_run (kind, started_at) VALUES ('ingest', 'now')")
    conn.execute("INSERT INTO pipeline_run (kind, started_at) VALUES ('cohort', 'now')")


def test_tx_rolls_back_on_error(conn):
    with pytest.raises(RuntimeError):
        with db.tx(conn):
            _business(conn)
            raise RuntimeError("boom")
    assert conn.execute("SELECT count(*) FROM canonical_business").fetchone()[0] == 0
