import shutil
from datetime import datetime, timedelta, timezone

import pytest

from coverage_desk import coverage, pipeline
from tests.conftest import DEMO_DAY, SYNTHETIC


def _counts(conn):
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("canonical_business", "regulatory_event", "coverage_fact", "identity_review")}


def test_reingesting_identical_files_changes_nothing(loaded, cfg):
    before = _counts(loaded)
    stats = pipeline.ingest(loaded, SYNTHETIC, cfg)
    assert stats["files_new"] == 0 and stats["files_skipped_identical"] > 0
    assert _counts(loaded) == before


def test_eastmere_baseline_produces_no_events(loaded):
    rows = loaded.execute("SELECT DISTINCT first_seen_date FROM regulatory_event WHERE jurisdiction = 'EM'")
    assert {r[0] for r in rows} == {"2026-11-16", "2026-11-23"}           # never the baseline date
    assert loaded.execute("SELECT count(*) FROM regulatory_event WHERE jurisdiction = 'EM'"
                          " AND event_date IS NOT NULL").fetchone()[0] == 0


def test_mojibake_is_repaired_on_the_way_in(loaded):
    assert loaded.execute("SELECT 1 FROM canonical_business WHERE display_name = 'Étoile Fine Carpentry LLC'").fetchone()


def test_late_cancellation_filing_turns_coverage_into_a_lapse(conn, cfg, tmp_path):
    data = tmp_path / "data"
    shutil.copytree(SYNTHETIC, data)
    late = data / "coverage" / "policies_2026-11-28_cancellations.csv"
    held_back = late.read_text()
    late.unlink()
    pipeline.ingest(conn, data, cfg)
    policy_no = held_back.splitlines()[1].split(",")[0]
    cid = conn.execute("SELECT canonical_id FROM coverage_fact WHERE reference = ?", (policy_no,)).fetchone()[0]
    assert coverage.status_for(conn, cid, DEMO_DAY, cfg).code == "COVERED"
    late.write_text(held_back)
    pipeline.ingest(conn, data, cfg)
    assert coverage.status_for(conn, cid, DEMO_DAY, cfg).code == "LAPSED"


def test_coverage_filed_before_the_licence_is_linked_later(conn, cfg, tmp_path):
    data = tmp_path / "data"
    shutil.copytree(SYNTHETIC, data)
    (data / "northbridge_hold").mkdir()
    for f in (data / "northbridge").glob("*.csv"):
        f.rename(data / "northbridge_hold" / f.name)
    pipeline.ingest(conn, data, cfg)
    assert conn.execute("SELECT count(*) FROM coverage_fact WHERE canonical_id IS NOT NULL").fetchone()[0] < 10
    for f in (data / "northbridge_hold").glob("*.csv"):
        f.rename(data / "northbridge" / f.name)
    stats = pipeline.ingest(conn, data, cfg)
    assert stats.get("coverage_relinked", 0) > 0


def test_run_guard_records_success_failure_and_blocks_overlap(conn):
    with pipeline.run_guard(conn, "ingest") as stats:
        with pytest.raises(pipeline.AlreadyRunning):
            with pipeline.run_guard(conn, "ingest"):
                pass
        stats["x"] = 1
    with pytest.raises(ZeroDivisionError):
        with pipeline.run_guard(conn, "ingest"):
            1 / 0
    rows = conn.execute("SELECT ok, error FROM pipeline_run ORDER BY id").fetchall()
    assert [r["ok"] for r in rows] == [1, 0] and "ZeroDivisionError" in rows[1]["error"]


def test_stale_running_job_is_expired_not_ignored(conn):
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(microsecond=0).isoformat()
    conn.execute("INSERT INTO pipeline_run (kind, started_at) VALUES ('ingest', ?)", (old,))
    with pipeline.run_guard(conn, "ingest"):
        pass
    first = conn.execute("SELECT ok, error FROM pipeline_run ORDER BY id LIMIT 1").fetchone()
    assert first["ok"] == 0 and "abandoned" in first["error"]
