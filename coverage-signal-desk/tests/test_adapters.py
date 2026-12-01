import csv

from coverage_desk.adapters import northbridge
from coverage_desk.models import AdapterReport

HEADER = ["license_no", "license_type", "holder_kind", "legal_name", "dba", "entity_id", "phone", "street",
          "city", "postal", "status", "effective_date", "expiration_date"]


def _nb(tmp_path, rows):
    p = tmp_path / "nb.csv"
    with p.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({**dict.fromkeys(HEADER, ""), "license_no": "PC1", "license_type": "PC",
                        "holder_kind": "business", "legal_name": "A LLC", "status": "ACTIVE",
                        "effective_date": "2026-11-20", "expiration_date": "2028-11-20", **r})
    return p


def _parse(tmp_path, cfg, rows):
    report = AdapterReport("t")
    return list(northbridge.parse(_nb(tmp_path, rows), cfg, report)), report


def test_first_term_business_is_a_launch_event(tmp_path, cfg):
    events, report = _parse(tmp_path, cfg, [{}])
    assert len(events) == 1 and events[0].event_date == "2026-11-20" and events[0].trade == "plumbing"
    assert report.kept == 1


def test_renewal_with_unadvanced_effective_date_is_not_new(tmp_path, cfg):
    # effective date stays at the original issue; expiration has moved out two terms
    events, report = _parse(tmp_path, cfg, [{"effective_date": "2022-11-20", "expiration_date": "2026-11-20"}])
    assert events == [] and report.rejected == {"renewal_not_first_term": 1}


def test_status_is_an_exact_match(tmp_path, cfg):
    events, report = _parse(tmp_path, cfg, [{"status": "REINSTATED"}, {"status": "NOT ACTIVE"}, {"status": "Active"}])
    assert len(events) == 1 and report.rejected == {"status_not_active": 2}


def test_individuals_applicants_and_unconfigured_lanes_are_never_callable(tmp_path, cfg):
    events, report = _parse(tmp_path, cfg, [{"holder_kind": "individual"}, {"holder_kind": "applicant"},
                                            {"license_type": "GC"}])
    assert events == []
    assert report.rejected == {"not_a_business": 2, "lane_not_configured": 1}


def test_unparseable_dates_are_counted_not_guessed(tmp_path, cfg):
    events, report = _parse(tmp_path, cfg, [{"effective_date": "11/20/2026"}])
    assert events == [] and report.rejected == {"unparseable_date": 1}
