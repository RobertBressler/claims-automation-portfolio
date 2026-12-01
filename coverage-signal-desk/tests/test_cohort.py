from datetime import date, timedelta

import pytest

from coverage_desk import cohort, ledger
from tests.conftest import DEMO_DAY, add_business, event


def _count(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def test_synthetic_day_explains_every_exclusion(loaded, cfg):
    res = cohort.build(loaded, DEMO_DAY, cfg)
    assert 0 < len(res.entries) < cfg.cohort["target"]
    assert res.short_reason and "not padded" in res.short_reason
    for reason in ("coverage_in_force", "within_filing_grace", "status_review_hold",
                   "no_phone_reachability_gate", "suppressed_do_not_contact", "outside_eligibility_window"):
        assert res.exclusions.get(reason), reason
    assert all(e.coverage_code != "COVERED" for e in res.entries)
    scores = [e.score for e in res.entries]
    assert scores == sorted(scores, reverse=True)


def test_rebuilding_a_day_returns_the_frozen_cohort(loaded, cfg):
    first = cohort.build(loaded, DEMO_DAY, cfg)
    again = cohort.build(loaded, DEMO_DAY, cfg)
    assert again.already_frozen
    assert [r["canonical_id"] for r in cohort.load(loaded, DEMO_DAY)] == [e.canonical_id for e in first.entries]
    assert _count(loaded, "SELECT count(*) FROM work_item") == len(first.entries)


def test_preview_writes_nothing(loaded, cfg):
    res = cohort.build(loaded, DEMO_DAY, cfg, preview=True)
    assert res.entries
    assert _count(loaded, "SELECT count(*) FROM cohort") == 0
    assert _count(loaded, "SELECT count(*) FROM work_item") == 0


def test_weekends_are_refused(conn, cfg):
    with pytest.raises(ValueError, match="weekend"):
        cohort.build(conn, date(2026, 11, 28), cfg)


def test_cap_is_respected_and_overflow_counted(loaded, cfg_with):
    small = cfg_with(cohort={"target": 3})
    res = cohort.build(loaded, DEMO_DAY, small)
    assert len(res.entries) == 3 and res.exclusions["below_cutoff_today"] > 0 and res.short_reason is None


def test_unworked_items_carry_forward_as_the_same_work_item(loaded, cfg_with):
    small = cfg_with(cohort={"target": 3})
    monday = cohort.build(loaded, DEMO_DAY, small)
    worked = monday.entries[0]
    ledger.claim_initial(loaded, canonical_id=worked.canonical_id, work_item_id=worked.work_item_id,
                         cohort_date=DEMO_DAY, claimed_by="t")
    tuesday = DEMO_DAY + timedelta(days=1)
    cohort.build(loaded, tuesday, small)
    rows = cohort.load(loaded, tuesday)
    carried = {r["work_item_id"] for r in rows if r["carried"]}
    assert carried == {e.work_item_id for e in monday.entries[1:]}
    assert worked.canonical_id not in {r["canonical_id"] for r in rows}      # never comes back


def test_open_items_expire_after_their_window(conn, cfg):
    cid = add_business(conn, event(event_date="2026-11-10"))   # NO_RECORD, past grace, window 30d
    day = date(2026, 11, 30)
    assert [e.canonical_id for e in cohort.build(conn, day, cfg).entries] == [cid]
    later = date(2026, 12, 14)                                  # 34 days after the event
    assert cohort.build(conn, later, cfg).entries == []
    assert _count(conn, "SELECT count(*) FROM work_item WHERE status = 'EXPIRED'") == 1


def test_filing_grace_protects_brand_new_licences(conn, cfg):
    add_business(conn, event(event_date="2026-11-27"))         # 3 days old, nothing filed yet
    res = cohort.build(conn, date(2026, 11, 30), cfg)
    assert res.entries == [] and res.exclusions == {"within_filing_grace": 1}
