from datetime import date

import pytest

from coverage_desk import coverage
from tests.conftest import add_business, event

AS_OF = date(2026, 11, 30)


def _fact(conn, cid, kind="POLICY", eff="2026-06-01", exp="2027-06-01", cancel=None, ref="WC-1"):
    rid = conn.execute("SELECT id FROM source_record LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO coverage_fact (dedupe_key, canonical_id, source_record_id, kind, reference, carrier,"
                 " effective_date, expiration_date, cancellation_date) VALUES (?, ?, ?, ?, ?, 'Example Mutual',"
                 " ?, ?, ?)", (f"{kind}:{ref}", cid, rid, kind, ref, eff, exp, cancel))


@pytest.fixture
def cid(conn):
    return add_business(conn, event())


def test_policy_in_force(conn, cid, cfg):
    _fact(conn, cid)
    assert coverage.status_for(conn, cid, AS_OF, cfg).code == "COVERED"


def test_cancellation_before_as_of_is_a_lapse(conn, cid, cfg):
    _fact(conn, cid, cancel="2026-10-15")
    s = coverage.status_for(conn, cid, AS_OF, cfg)
    assert s.code == "LAPSED" and "cancelled 2026-10-15" in s.detail


def test_coverage_ends_at_the_start_of_the_cancellation_day(conn, cid, cfg):
    _fact(conn, cid, cancel=AS_OF.isoformat())
    assert coverage.status_for(conn, cid, AS_OF, cfg).code == "LAPSED"


def test_policy_starting_tomorrow_is_not_coverage_today(conn, cid, cfg):
    _fact(conn, cid, eff="2026-12-01", exp="2027-12-01")
    assert coverage.status_for(conn, cid, AS_OF, cfg).code == "NO_RECORD"


def test_old_expiry_is_no_record_not_a_lapse(conn, cid, cfg):
    _fact(conn, cid, eff="2024-01-01", exp="2025-01-01")
    assert coverage.status_for(conn, cid, AS_OF, cfg).code == "NO_RECORD"


def test_exemption_covers_officers_only(conn, cid, cfg):
    _fact(conn, cid, kind="EXEMPTION", ref="EX-1", eff="2026-01-01", exp="2028-01-01")
    s = coverage.status_for(conn, cid, AS_OF, cfg)
    assert s.code == "EXEMPT_OFFICERS_ONLY" and "employees not covered" in s.detail


def test_revoked_exemption_does_not_count(conn, cid, cfg):
    _fact(conn, cid, kind="EXEMPTION", ref="EX-1", eff="2026-01-01", exp="2028-01-01", cancel="2026-11-01")
    assert coverage.status_for(conn, cid, AS_OF, cfg).code == "NO_RECORD"


def test_policy_beats_exemption(conn, cid, cfg):
    _fact(conn, cid, kind="EXEMPTION", ref="EX-1", eff="2026-01-01", exp="2028-01-01")
    _fact(conn, cid)
    assert coverage.status_for(conn, cid, AS_OF, cfg).code == "COVERED"
