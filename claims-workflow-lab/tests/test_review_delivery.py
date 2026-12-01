"""Policy lookup, server-enforced approval, audit history, and delivery to the simulated claims system."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from claims_lab.app import create_app
from claims_lab.workbench import delivery
from conftest import CARRIER_A, login


def new_claim(client, **over):
    return client.post("/api/v1/intake/carrier/sim-carrier-a", json={**CARRIER_A, **over}).json()["claim_id"]


def detail(client, auth, cid):
    return client.get(f"/api/v1/claims/{cid}", headers=auth).json()


def approve(client, auth, cid):
    r = client.post(f"/api/v1/claims/{cid}/approve", headers=auth, json={"confirm": True, "note": "reviewed (synthetic)"})
    assert r.status_code == 200, r.text


def drain(client, n=1):
    st = client.app.state
    out = []
    for _ in range(n):
        out += delivery.run_due(st.db, st.settings)
    return out


# ---------------------------------------------------------------- policy lookup
def test_policy_lookup_match_found(client, auth):
    d = detail(client, auth, new_claim(client))
    assert d["policy_lookups"][-1]["outcome"] == "match_found"
    assert d["policy_lookups"][-1]["result"]["matches"][0]["policyNumber"] == "WC-SIM-10021"


def test_policy_api_unavailable_is_a_system_error_not_no_coverage(client, auth, sim):
    sim.set(policy_mode="unavailable")
    cid = new_claim(client)
    d = detail(client, auth, cid)
    look = d["policy_lookups"][-1]
    assert look["outcome"] == "unavailable" and "503" in look["error"] and look.get("result") is None
    task = next(t for t in d["tasks"] if t["task_key"] == "policy:unavailable")
    assert "not evidence about coverage" in task["detail"]
    assert "coverage" not in json.dumps(d["fields"]).lower()        # nothing about coverage was written to the claim
    sim.set(policy_mode="ok")                                       # reviewer retries once the API is back
    r = client.post(f"/api/v1/claims/{cid}/policy-lookup", headers=auth)
    assert r.json()["outcome"] == "match_found"
    d = detail(client, auth, cid)
    assert next(t for t in d["tasks"] if t["task_key"] == "policy:unavailable")["status"] == "done"


def test_policy_api_timeout_is_also_unavailable(client, auth, sim):
    sim.set(policy_mode="slow")
    d = detail(client, auth, new_claim(client))
    assert d["policy_lookups"][-1]["outcome"] == "unavailable"


def test_no_match_is_worded_as_no_record_not_no_coverage(client, auth):
    d = detail(client, auth, new_claim(client, claimRef="NM-X", empName="Nonexistent Fictional Co", polNo="WC-NOPE"))
    assert d["policy_lookups"][-1]["outcome"] == "no_match_returned"
    task = next(t for t in d["tasks"] if t["task_key"] == "policy:no_match")
    assert "not a coverage determination" in task["detail"]


# ---------------------------------------------------------------- authorisation + approval
def test_staff_endpoints_require_a_signed_in_reviewer(client):
    cid = new_claim(client)
    assert client.get("/api/v1/claims").status_code == 401
    assert client.get(f"/api/v1/claims/{cid}").status_code == 401
    assert client.post(f"/api/v1/claims/{cid}/approve", json={"confirm": True, "note": "nope"}).status_code == 401
    assert client.post(f"/api/v1/claims/{cid}/submit").status_code == 401
    assert client.post(f"/api/v1/claims/{cid}/submit", headers={"Authorization": "Bearer forged"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"reviewer_id": "r.alvarez", "demo_pin": "wrong"}).status_code == 401


def test_submit_without_approval_is_refused_by_the_server(client, auth, sim):
    cid = new_claim(client)
    r = client.post(f"/api/v1/claims/{cid}/submit", headers=auth)
    assert r.status_code == 409 and "not been approved" in r.json()["error"]
    d = detail(client, auth, cid)
    assert d["deliveries"] == [] and sim.received(cid) == []
    assert any(t["kind"] == "submission_refused" and t["actor"] == "r.alvarez" for t in d["timeline"])


def test_approval_is_refused_while_blockers_remain(client, auth):
    cid = client.post("/api/v1/intake/form", json={"claimant_name": "Lee Example"}).json()["claim_id"]
    r = client.post(f"/api/v1/claims/{cid}/approve", headers=auth, json={"confirm": True, "note": "try"})
    assert r.status_code == 409
    assert "Employer is not provided" in r.json()["reasons"]
    assert any(t["kind"] == "approval_refused" for t in detail(client, auth, cid)["timeline"])


def test_approval_must_be_explicit(client, auth):
    cid = new_claim(client)
    assert client.post(f"/api/v1/claims/{cid}/approve", headers=auth, json={"confirm": False, "note": "x y z"}).status_code == 422
    assert client.post(f"/api/v1/claims/{cid}/approve", headers=auth, json={"confirm": True}).status_code == 422


def test_correction_is_attributed_and_history_is_kept(client, auth):
    cid = new_claim(client)
    other = login(client, "t.okafor", "demo-5678")
    r = client.post(f"/api/v1/claims/{cid}/corrections", headers=other,
                    json={"field": "body_part", "state": "known", "value": "left shoulder", "note": "clinic note says shoulder (synthetic)"})
    assert r.status_code == 200 and r.json()["recorded_by"] == "t.okafor"
    d = detail(client, auth, cid)
    f = next(x for x in d["fields"] if x["field"] == "body_part")
    assert f["value"] == "left shoulder" and [h["value"] for h in f["history"]] == ["lower back", "left shoulder"]
    assert f["history"][1]["recorded_by"] == "t.okafor" and f["history"][0]["source_kind"] == "sim_carrier_a"
    ev = next(t for t in d["timeline"] if t["kind"] == "reviewer_corrected_value")
    assert ev["actor"] == "t.okafor" and ev["detail"]["before"]["value"] == "lower back" and ev["detail"]["after"]["value"] == "left shoulder"


def test_invalid_corrections_are_rejected(client, auth):
    cid = new_claim(client)
    post = lambda body: client.post(f"/api/v1/claims/{cid}/corrections", headers=auth, json=body).status_code
    assert post({"field": "missed_work", "state": "known", "value": "nope", "note": "bad type"}) == 422
    assert post({"field": "date_of_injury", "state": "known", "value": "next Tuesday", "note": "bad date"}) == 422
    assert post({"field": "missed_work", "state": "unknown", "value": False, "note": "unknown with value"}) == 422
    assert post({"field": "not_a_field", "state": "known", "value": "x", "note": "bad field"}) == 422
    assert post({"field": "body_part", "state": "known", "value": "knee"}) == 422         # note is mandatory


def test_change_after_approval_revokes_it(client, auth):
    cid = new_claim(client)
    approve(client, auth, cid)
    client.post(f"/api/v1/claims/{cid}/corrections", headers=auth,
                json={"field": "body_part", "state": "known", "value": "knee", "note": "late correction"})
    d = detail(client, auth, cid)
    assert d["claim"]["review_status"] == "needs_review"
    assert any(t["kind"] == "approval_revoked" for t in d["timeline"])
    assert client.post(f"/api/v1/claims/{cid}/submit", headers=auth).status_code == 409


# ---------------------------------------------------------------- delivery
def test_approved_claim_is_delivered_with_explicit_unknowns(client, auth, sim):
    cid = new_claim(client)
    approve(client, auth, cid)
    r = client.post(f"/api/v1/claims/{cid}/submit", headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "delivered"
    d = detail(client, auth, cid)
    dl = d["deliveries"][0]
    assert dl["status"] == "delivered" and dl["receipt"]["receiptId"].startswith("SIMRCPT-") and dl["approved_by"] == "r.alvarez"
    got = sim.received(cid)
    assert len(got) == 1
    body = got[0]["body"]
    assert body["workStatus"]["missedWork"] == "no" and body["workStatus"]["restrictions"] == "unknown"
    assert body["workStatus"]["reducedHours"] == "not_provided"         # never silently turned into "no"
    assert body["loss"]["date"] == "2026-11-03" and body["approval"]["approvedBy"] == "r.alvarez"


def test_submitting_twice_does_not_create_a_second_delivery_or_record(client, auth, sim):
    cid = new_claim(client)
    approve(client, auth, cid)
    a = client.post(f"/api/v1/claims/{cid}/submit", headers=auth).json()
    b = client.post(f"/api/v1/claims/{cid}/submit", headers=auth).json()
    assert b["delivery_id"] == a["delivery_id"] and b["created"] is False
    assert len(detail(client, auth, cid)["deliveries"]) == 1 and len(sim.received(cid)) == 1


def test_delivered_claim_is_frozen(client, auth, sim):
    cid = new_claim(client)
    approve(client, auth, cid)
    client.post(f"/api/v1/claims/{cid}/submit", headers=auth)
    r = client.post(f"/api/v1/claims/{cid}/corrections", headers=auth,
                    json={"field": "body_part", "state": "known", "value": "knee", "note": "too late"})
    assert r.status_code == 409


def test_timeouts_are_retried_then_succeed(client, auth, sim):
    cid = new_claim(client)
    approve(client, auth, cid)
    sim.set(claims_mode="timeout", fault_count=2)
    assert client.post(f"/api/v1/claims/{cid}/submit", headers=auth).json()["status"] == "retry_scheduled"
    drain(client, 2)
    dl = detail(client, auth, cid)["deliveries"][0]
    assert dl["status"] == "delivered" and [a["outcome"] for a in dl["history"]] == ["timeout", "timeout", "accepted"]
    assert len(sim.received(cid)) == 1


def test_retries_are_bounded_and_exhaustion_is_visible(client, auth, sim):
    cid = new_claim(client)
    approve(client, auth, cid)
    sim.set(claims_mode="down")
    client.post(f"/api/v1/claims/{cid}/submit", headers=auth)
    drain(client, 6)                                    # more ticks than attempts allowed
    d = detail(client, auth, cid)
    dl = d["deliveries"][0]
    assert dl["status"] == "failed_exhausted" and dl["attempts"] == 3 == len(dl["history"])
    assert any(t["task_key"].startswith("delivery:") and t["status"] == "open" for t in d["tasks"])
    assert sim.received(cid) == []
    sim.set(claims_mode="ok")                           # a reviewer retries by hand: same key, still one record
    assert client.post(f"/api/v1/deliveries/{dl['id']}/retry", headers=auth).status_code == 200
    drain(client)
    assert detail(client, auth, cid)["deliveries"][0]["status"] == "delivered" and len(sim.received(cid)) == 1


def test_lost_response_after_receiver_accepted_does_not_duplicate(client, auth, sim):
    cid = new_claim(client)
    approve(client, auth, cid)
    sim.set(claims_mode="accept_then_drop", fault_count=1)
    assert client.post(f"/api/v1/claims/{cid}/submit", headers=auth).json()["status"] == "retry_scheduled"
    assert len(sim.received(cid)) == 1                  # the receiver has it, but we never heard back
    drain(client)
    dl = detail(client, auth, cid)["deliveries"][0]
    assert dl["status"] == "delivered"
    assert [a["outcome"] for a in dl["history"]] == ["timeout", "confirmed_already_received"]
    assert len(sim.received(cid)) == 1                  # still exactly one record
    assert dl["receipt"]["receiptId"] == sim.received(cid)[0]["receiptId"]


def test_rejected_record_is_not_retried(client, auth, sim, monkeypatch):
    cid = new_claim(client)
    approve(client, auth, cid)
    monkeypatch.setattr(delivery, "build_fnol_payload", lambda c, claim_id: {"externalRef": claim_id})   # receiver will 422
    assert client.post(f"/api/v1/claims/{cid}/submit", headers=auth).json()["status"] == "failed_rejected"
    assert drain(client, 2) == []


def test_restart_mid_delivery_recovers_without_duplicate(settings, speech, sim, monkeypatch):
    """The process dies after the receiver stored the record but before we wrote the outcome."""
    real_post = httpx.post

    def post_then_crash(*a, **kw):
        real_post(*a, **kw)                       # the receiver accepts and stores the record
        raise RuntimeError("process killed")  # ...and we never record the response

    with TestClient(create_app(settings, speech=speech)) as c1:
        auth = login(c1)
        cid = new_claim(c1)
        approve(c1, auth, cid)
        monkeypatch.setattr(delivery.httpx, "post", post_then_crash)
        with pytest.raises(RuntimeError, match="process killed"):
            c1.post(f"/api/v1/claims/{cid}/submit", headers=auth)
        assert detail(c1, auth, cid)["deliveries"][0]["status"] == "in_progress"
    monkeypatch.setattr(delivery.httpx, "post", real_post)
    assert len(sim.received(cid)) == 1

    with TestClient(create_app(settings, speech=speech)) as c2:     # "restart": same data directory, new process state
        auth = login(c2)
        dl = detail(c2, auth, cid)["deliveries"][0]
        assert dl["status"] == "retry_scheduled" and dl["history"][0]["outcome"] == "interrupted_by_restart"
        drain(c2)
        d = detail(c2, auth, cid)
        dl = d["deliveries"][0]
        assert dl["status"] == "delivered" and dl["history"][-1]["outcome"] == "confirmed_already_received"
        assert any(t["kind"] == "delivery_recovered_after_restart" for t in d["timeline"])
    assert len(sim.received(cid)) == 1
