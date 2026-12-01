from coverage_desk import scoring


def test_score_is_the_sum_of_its_explained_parts(cfg):
    s = scoring.score(coverage_code="LAPSED", trade="roofing", event_age_days=5, credential_count=2, cfg=cfg)
    assert s.score == sum(p for p, _ in s.reasons) == 40 + 25 + 20 + 5
    assert any("class 5551" in text for _, text in s.reasons)


def test_unknown_issue_date_is_never_presented_as_an_age(cfg):
    s = scoring.score(coverage_code="NO_RECORD", trade="plumbing", event_age_days=None, credential_count=1, cfg=cfg)
    texts = " ".join(t for _, t in s.reasons)
    assert "publishes no issue date" in texts and "day(s) ago" not in texts


def test_stale_events_earn_no_freshness_points(cfg):
    s = scoring.score(coverage_code="NO_RECORD", trade="plumbing", event_age_days=45, credential_count=1, cfg=cfg)
    assert (0, "licensed 45 day(s) ago") in s.reasons
