"""Human approval rules, including attempts to bypass them."""

import json

import pytest

from cig.review import service as review
from cig.review.service import ReviewError


def item(gw, doc_id):
    return gw.conn.execute("SELECT * FROM work_items WHERE document_id=?", (doc_id,)).fetchone()


@pytest.fixture
def loaded(gateway):
    for d in gateway.ingest_samples():
        gateway.process(d)
    return gateway


def test_clean_document_approval_creates_exactly_one_posting(loaded):
    it = item(loaded, "c1-froi")
    res = review.decide(loaded, it["id"], "approve", "a.rivera", it["version"])
    assert len(res["idempotency_key"]) == 64
    with pytest.raises(ReviewError) as e:
        review.decide(loaded, it["id"], "approve", "a.rivera", it["version"])
    assert e.value.status == 409
    rows = loaded.conn.execute("SELECT * FROM outbox").fetchall()
    assert len(rows) == 1
    payload = json.loads(rows[0]["payload"])
    assert payload["claim_number"] == "WC-2026-004117" and "No compensability decision" in payload["scope"]
    assert "claimant_ssn_last4" not in payload["fields"]


@pytest.mark.parametrize("actor", ["model:openai_compatible", "system", "", "admin"])
def test_non_human_actors_cannot_decide(loaded, actor):
    it = item(loaded, "c1-froi")
    with pytest.raises(ReviewError) as e:
        review.decide(loaded, it["id"], "approve", actor, it["version"])
    assert e.value.status == 401


def test_stale_version_refused(loaded):
    it = item(loaded, "c1-froi")
    with pytest.raises(ReviewError) as e:
        review.decide(loaded, it["id"], "approve", "a.rivera", it["version"] - 1)
    assert e.value.status == 409


def test_blocking_issues_need_written_overrides(loaded):
    it = item(loaded, "c2-bill")  # date-of-injury conflict (blocking)
    with pytest.raises(ReviewError, match="override reason"):
        review.decide(loaded, it["id"], "approve", "a.rivera", it["version"])
    with pytest.raises(ReviewError, match="override reason"):
        review.decide(loaded, it["id"], "approve", "a.rivera", it["version"], {"DATE_OF_INJURY_CONFLICT": "ok"})
    review.decide(loaded, it["id"], "approve", "a.rivera", it["version"],
                  {"DATE_OF_INJURY_CONFLICT": "Provider confirmed by phone the DOI is 04/02/2026"})
    assert item(loaded, "c2-bill")["status"] == "approved"


def test_security_flags_need_a_supervisor(loaded):
    it = item(loaded, "c5-bill-injection")
    reason = {"PROMPT_INJECTION_SUSPECTED": "Charges verified against the itemised lines; note ignored"}
    with pytest.raises(ReviewError) as e:
        review.decide(loaded, it["id"], "approve", "a.rivera", it["version"], reason)
    assert e.value.status == 403
    review.decide(loaded, it["id"], "approve", "k.osei", it["version"], reason)


def test_unknown_claim_cannot_be_overridden_but_can_be_corrected(loaded):
    it = item(loaded, "c5-status-wrong-id")
    overrides = {"CLAIM_NUMBER_UNKNOWN": "x" * 20, "SSN_MISMATCH": "x" * 20}
    with pytest.raises(ReviewError, match="CLAIM_NUMBER_UNKNOWN"):
        review.decide(loaded, it["id"], "approve", "k.osei", it["version"], overrides)
    v = review.correct(loaded, it["id"], "claim_number", "WC-2026-004299", "Transposed digits; confirmed with clinic",
                       "a.rivera", it["version"])
    fresh = item(loaded, "c5-status-wrong-id")
    codes = {i["code"] for i in json.loads(fresh["issues"])}
    assert fresh["matched_claim"] == "WC-2026-004299" and "CLAIM_NUMBER_UNKNOWN" not in codes and "SSN_MISMATCH" in codes
    assert fresh["version"] == v


def test_unreadable_documents_cannot_be_approved(loaded):
    it = item(loaded, "x-garbled")
    with pytest.raises(ReviewError, match="UNREADABLE_DOCUMENT"):
        review.decide(loaded, it["id"], "approve", "k.osei", it["version"], {"UNREADABLE_DOCUMENT": "x" * 30})


def test_request_info_and_reject(loaded):
    it = item(loaded, "c4-froi-incomplete")
    review.decide(loaded, it["id"], "request_info", "a.rivera", it["version"])
    d = loaded.conn.execute("SELECT * FROM decisions WHERE work_item_id=?", (it["id"],)).fetchone()
    assert "Required for a first report of injury" in d["request_text"]
    assert item(loaded, "c4-froi-incomplete")["status"] == "needs_info"
    it2 = item(loaded, "x-unrelated")
    with pytest.raises(ReviewError, match="reason"):
        review.decide(loaded, it2["id"], "reject", "a.rivera", it2["version"])
    review.decide(loaded, it2["id"], "reject", "a.rivera", it2["version"], reason="Not a claim document")
    assert loaded.conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0


def test_invalid_correction_rejected(loaded):
    it = item(loaded, "c1-bill")
    with pytest.raises(ReviewError, match="not a valid"):
        review.correct(loaded, it["id"], "date_of_service", "yesterday-ish", "typo fix", "a.rivera", it["version"])
    with pytest.raises(ReviewError, match="cannot be corrected"):
        review.correct(loaded, it["id"], "approved", "yes", "because", "a.rivera", it["version"])


def test_identity_mismatch_cannot_be_overridden(loaded):
    it = item(loaded, "c5-status-wrong-id")
    v = review.correct(loaded, it["id"], "claim_number", "WC-2026-004299", "Transposed digits; confirmed with clinic",
                       "a.rivera", it["version"])
    with pytest.raises(ReviewError, match="SSN_MISMATCH"):
        review.decide(loaded, it["id"], "approve", "k.osei", v, {"SSN_MISMATCH": "looks like a typo to me"})
