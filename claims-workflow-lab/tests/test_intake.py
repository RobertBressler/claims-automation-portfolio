"""Workflow A intake: two simulated carrier formats, the form, unknowns, dates, conflicts."""
import copy

from conftest import CARRIER_A, CARRIER_B


def fields(client, auth, claim_id):
    d = client.get(f"/api/v1/claims/{claim_id}", headers=auth).json()
    return d, {f["field"]: f for f in d["fields"]}


def test_carrier_a_maps_to_canonical(client, auth):
    r = client.post("/api/v1/intake/carrier/sim-carrier-a", json=CARRIER_A)
    assert r.status_code == 200, r.text
    d, f = fields(client, auth, r.json()["claim_id"])
    assert f["claimant_name"]["value"] == "Dana Sample"
    assert f["date_of_injury"]["value"] == {"value": "2026-11-03", "precision": "day", "raw": "11/03/2026"}
    assert f["missed_work"]["status"] == "known" and f["missed_work"]["value"] is False       # N -> false
    assert f["restrictions"]["status"] == "unknown" and f["restrictions"]["value"] is None    # U -> unknown, not false
    assert f["reduced_hours"]["status"] == "not_provided"                                     # absent -> nothing recorded
    assert f["treatment_level"]["value"] == "clinic_or_urgent_care"
    # original payload and source identifiers are preserved verbatim
    sub = d["submissions"][0]
    assert sub["raw"] == CARRIER_A and sub["source_record_id"] == "NM-2026-000123" and sub["format"] == "sim-carrier-a"
    ev = f["date_of_injury"]["history"][0]["evidence"][0]
    assert ev["ref"].endswith("#/doi") and ev["quote"] == "11/03/2026"


def test_carrier_b_maps_to_canonical_with_different_shape(client, auth):
    r = client.post("/api/v1/intake/carrier/sim-carrier-b", json=CARRIER_B)
    assert r.status_code == 200, r.text
    _, f = fields(client, auth, r.json()["claim_id"])
    assert f["claimant_name"]["value"] == "Dana Sample"                    # "Sample, Dana" re-ordered
    assert f["date_of_injury"]["value"]["value"] == "2026-11-04"
    assert f["missed_work"]["status"] == "unknown"                         # "unknown" string
    assert f["restrictions"]["status"] == "not_provided"                   # null -> not provided
    assert f["reduced_hours"]["value"] is False
    assert f["treatment_level"]["value"] == "clinic_or_urgent_care"


def test_partial_date_keeps_its_precision(client, auth):
    p = copy.deepcopy(CARRIER_B)
    p["injury"]["occurred"] = {"year": 2026, "month": 11, "day": None}
    r = client.post("/api/v1/intake/carrier/sim-carrier-b", json=p).json()
    _, f = fields(client, auth, r["claim_id"])
    assert f["date_of_injury"]["value"]["value"] == "2026-11"              # no day invented
    assert f["date_of_injury"]["value"]["precision"] == "month"
    assert any("day not invented" in i for i in r["issues"])


def test_unparseable_date_is_kept_raw_and_flagged(client, auth):
    p = {**CARRIER_A, "claimRef": "NM-BAD-DATE", "doi": "13/45/2026"}
    r = client.post("/api/v1/intake/carrier/sim-carrier-a", json=p).json()
    d, f = fields(client, auth, r["claim_id"])
    assert f["date_of_injury"]["status"] == "not_provided"
    assert any("13/45/2026" in i and "no date invented" in i for i in r["issues"])
    assert d["submissions"][0]["raw"]["doi"] == "13/45/2026"
    assert any(t["title"].startswith("Clarify a value") for t in d["tasks"])
    assert "Date of injury is not provided" in d["approval_blockers"]


def test_unrecognised_flag_is_not_coerced(client, auth):
    p = {**CARRIER_A, "claimRef": "NM-FLAG", "lostTimeInd": "MAYBE"}
    r = client.post("/api/v1/intake/carrier/sim-carrier-a", json=p).json()
    _, f = fields(client, auth, r["claim_id"])
    assert f["missed_work"]["status"] == "not_provided"
    assert any("MAYBE" in i for i in r["issues"])


def test_malformed_payloads_are_rejected_with_readable_errors(client, auth):
    r = client.post("/api/v1/intake/carrier/sim-carrier-a", json={"formatVersion": "A1"})
    assert r.status_code == 422 and "claimRef" in str(r.json())
    r = client.post("/api/v1/intake/carrier/sim-carrier-b", json={"schema": "something/else", "meta": {}})
    assert r.status_code == 422
    r = client.post("/api/v1/intake/carrier/not-a-format", json={})
    assert r.status_code == 404
    r = client.post("/api/v1/intake/form", json={"missed_work": "maybe"})
    assert r.status_code == 422
    r = client.post("/api/v1/intake/form", json={"surprise": 1})
    assert r.status_code == 422
    assert client.get("/api/v1/claims", headers=auth).json() == []          # nothing was created


def test_form_distinguishes_unknown_from_no_and_blank(client, auth):
    r = client.post("/api/v1/intake/form", json={"claimant_name": "Lee Example", "missed_work": "unknown",
                                                "restrictions": "no", "treatment_received": ""})
    _, f = fields(client, auth, r.json()["claim_id"])
    assert f["missed_work"]["status"] == "unknown"
    assert f["restrictions"]["status"] == "known" and f["restrictions"]["value"] is False
    assert f["treatment_received"]["status"] == "not_provided"


def test_same_payload_twice_is_idempotent(client, auth):
    a = client.post("/api/v1/intake/carrier/sim-carrier-a", json=CARRIER_A).json()
    b = client.post("/api/v1/intake/carrier/sim-carrier-a", json=CARRIER_A).json()
    assert b["duplicate"] is True and b["claim_id"] == a["claim_id"] and b["facts_recorded"] == 0
    assert len(client.get("/api/v1/claims", headers=auth).json()) == 1


def test_update_from_same_source_is_a_correction_not_a_conflict(client, auth):
    a = client.post("/api/v1/intake/carrier/sim-carrier-a", json=CARRIER_A).json()
    b = client.post("/api/v1/intake/carrier/sim-carrier-a", json={**CARRIER_A, "bodyPart": "left shoulder"}).json()
    assert b["claim_id"] == a["claim_id"] and not b["duplicate"]
    d, f = fields(client, auth, a["claim_id"])
    assert f["body_part"]["status"] == "known" and f["body_part"]["value"] == "left shoulder"
    assert [h["value"] for h in f["body_part"]["history"]] == ["lower back", "left shoulder"]   # history kept
    assert len(d["submissions"]) == 2 and not d["discrepancies"]


def test_two_sources_disagreeing_opens_a_discrepancy_and_reviewer_resolves_it(client, auth):
    a = client.post("/api/v1/intake/carrier/sim-carrier-a", json=CARRIER_A).json()
    b = client.post(f"/api/v1/intake/carrier/sim-carrier-b?claim_id={a['claim_id']}", json=CARRIER_B).json()
    assert "date_of_injury" in b["open_discrepancies"]
    d, f = fields(client, auth, a["claim_id"])
    assert f["date_of_injury"]["status"] == "conflict" and f["date_of_injury"]["value"] is None
    assert f["missed_work"]["status"] == "known" and f["missed_work"]["value"] is False   # unknown does not conflict with known
    assert f["employer_name"]["status"] == "known"                                        # agreement is not a conflict
    assert "Unresolved conflict on Date of injury" in d["approval_blockers"]
    disc = next(x for x in d["discrepancies"] if x["field"] == "date_of_injury")
    fact_a = f["date_of_injury"]["history"][0]["fact_id"]
    r = client.post(f"/api/v1/claims/{a['claim_id']}/discrepancies/{disc['id']}/resolve", headers=auth,
                    json={"accept_fact_id": fact_a, "note": "Employer confirmed the 3rd by phone (synthetic)"})
    assert r.status_code == 200, r.text
    d, f = fields(client, auth, a["claim_id"])
    assert f["date_of_injury"]["status"] == "known" and f["date_of_injury"]["value"]["value"] == "2026-11-03"
    assert len(f["date_of_injury"]["history"]) == 3                                       # both sources + reviewer decision
    resolved = next(x for x in d["discrepancies"] if x["field"] == "date_of_injury" and x["status"] == "resolved")
    assert resolved["resolved_by"] == "r.alvarez"
    assert any(t["kind"] == "reviewer_accepted_value" and t["actor"] == "r.alvarez" for t in d["timeline"])


def test_coarser_date_from_second_source_is_not_a_conflict(client, auth):
    a = client.post("/api/v1/intake/carrier/sim-carrier-a", json=CARRIER_A).json()
    p = copy.deepcopy(CARRIER_B)
    p["injury"]["occurred"] = {"year": 2026, "month": 11, "day": None}
    client.post(f"/api/v1/intake/carrier/sim-carrier-b?claim_id={a['claim_id']}", json=p)
    _, f = fields(client, auth, a["claim_id"])
    assert f["date_of_injury"]["status"] == "known" and f["date_of_injury"]["value"]["value"] == "2026-11-03"


def test_missing_information_and_tasks_are_listed(client, auth):
    r = client.post("/api/v1/intake/form", json={"claimant_name": "Lee Example"}).json()
    d, _ = fields(client, auth, r["claim_id"])
    assert set(d["summary"]["missing"]) >= {"employer_name", "date_of_injury", "missed_work"}
    assert any(t["task_key"] == "missing:employer_name" and t["status"] == "open" for t in d["tasks"])
    client.post(f"/api/v1/claims/{r['claim_id']}/corrections", headers=auth,
                json={"field": "employer_name", "state": "known", "value": "Redfern Roofing", "note": "from callback (synthetic)"})
    d, _ = fields(client, auth, r["claim_id"])
    assert any(t["task_key"] == "missing:employer_name" and t["status"] == "done" for t in d["tasks"])
