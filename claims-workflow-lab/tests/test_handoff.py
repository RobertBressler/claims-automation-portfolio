"""Human handoff: accepted, unanswered, disconnected, duplicated - and never mislabelled as completed."""
from datetime import timedelta

from claims_lab.db import utcnow
from claims_lab.interview import handoff
from conftest import login


def detail(client, auth, cid):
    return client.get(f"/api/v1/claims/{cid}", headers=auth).json()


def sweep(client, seconds_ahead):
    st = client.app.state
    with st.db.tx() as c:
        return handoff.sweep(c, st.settings, utcnow() + timedelta(seconds=seconds_ahead))


def test_accepted_handoff_with_two_way_chat_and_completion(client, auth, interview):
    out = interview.run("yes", "Can I talk to a real person please")
    hid = out["handoff"]["handoff_id"]
    assert out["handoff"]["status"] == "waiting" and out["handoff"]["channel"] == "local_text_chat"

    queue = client.get("/api/v1/staff/handoffs", headers=auth).json()
    assert queue[0]["id"] == hid and queue[0]["status"] == "waiting"
    # chat is closed until someone accepts
    assert client.post(f"/api/v1/interview/sessions/{interview.sid}/messages", json={"text": "hello?"}).status_code == 409
    assert client.post(f"/api/v1/staff/handoffs/{hid}/complete", headers=auth, json={"note": "nope"}).status_code == 409

    assert client.post(f"/api/v1/staff/handoffs/{hid}/accept", headers=auth).json()["status"] == "accepted"
    view = client.get(f"/api/v1/staff/handoffs/{hid}", headers=auth).json()       # staff see evidence + collected info
    assert view["session"]["escalations"][0]["reason_code"] == "HUMAN_REQUESTED"
    assert "real person" in view["session"]["escalations"][0]["evidence"][0]["quote"]
    assert any(f["field"] == "claimant_name" for f in view["collected"])
    assert any(t["speaker"] == "caller" for t in view["session"]["turns"])
    # accepted but nobody has spoken yet: still cannot be called completed
    assert client.post(f"/api/v1/staff/handoffs/{hid}/complete", headers=auth, json={"note": "too early"}).status_code == 409

    assert client.post(f"/api/v1/staff/handoffs/{hid}/messages", headers=auth, json={"text": "Hi, this is Rosa. How can I help?"}).json()["status"] == "active"
    assert client.post(f"/api/v1/interview/sessions/{interview.sid}/messages", json={"text": "I would rather explain it to a person."}).status_code == 200
    caller_view = interview.view()["handoff"]
    assert caller_view["status"] == "active" and caller_view["accepted_by"] == "r.alvarez"
    assert [m["sender"] for m in caller_view["messages"]] == ["system", "staff", "claimant"]

    other = login(client, "t.okafor", "demo-5678")                                 # someone else cannot hijack or close it
    assert client.post(f"/api/v1/staff/handoffs/{hid}/accept", headers=other).status_code == 409
    assert client.post(f"/api/v1/staff/handoffs/{hid}/messages", headers=other, json={"text": "me too"}).status_code == 409
    assert client.post(f"/api/v1/staff/handoffs/{hid}/complete", headers=other, json={"note": "mine"}).status_code == 409

    assert client.post(f"/api/v1/staff/handoffs/{hid}/complete", headers=auth, json={"note": "Took details by chat (synthetic)"}).json()["status"] == "completed"
    d = detail(client, auth, interview.claim_id)
    h = d["handoffs"][0]
    assert [t["to_status"] for t in h["transitions"]] == ["requested", "waiting", "accepted", "active", "completed"]
    assert h["transitions"][2]["actor"] == "r.alvarez" and h["outcome_note"].startswith("Took details")
    # completing the chat does not clear the escalation; that needs its own disposition
    assert d["escalations"][0]["status"] == "open"
    assert any("has no human disposition" in b for b in d["approval_blockers"])
    assert client.post(f"/api/v1/interview/sessions/{interview.sid}/messages", json={"text": "still there?"}).status_code == 409


def test_no_staff_available_times_out_and_stays_unresolved(client, auth, interview):
    out = interview.run("yes", "I want my adjuster")
    hid = out["handoff"]["handoff_id"]
    assert sweep(client, 10) == []                                    # still inside the wait
    assert sweep(client, 61) == [(hid, "timed_out")]
    d = detail(client, auth, interview.claim_id)
    h = d["handoffs"][0]
    assert h["status"] == "timed_out" and [t["to_status"] for t in h["transitions"]] == ["requested", "waiting", "timed_out"]
    assert "completed" not in [t["to_status"] for t in h["transitions"]]
    assert d["escalations"][0]["status"] == "open"                    # escalation is preserved
    task = next(t for t in d["tasks"] if t["task_key"] == f"handoff:{hid}")
    assert task["status"] == "open" and "No callback has been scheduled" in task["detail"]
    v = interview.view()
    assert v["session_state"] == "paused_escalated"
    assert "Nothing has been scheduled" in v["next_action"]["prompt_text"] and "cannot connect you" in v["next_action"]["prompt_text"]
    assert client.post(f"/api/v1/staff/handoffs/{hid}/accept", headers=auth).status_code == 409      # too late to accept
    # a casual later answer neither resumes automation nor quietly opens a new handoff
    out = interview.say("okay then, no I have not missed work")
    assert out["next_action"]["action"] == "wait_for_human" and out["session_state"] == "paused_escalated"
    assert len(detail(client, auth, interview.claim_id)["handoffs"]) == 1
    # asking again explicitly starts a new, separate attempt
    out = interview.say("Can I speak to a person now?")
    assert out["next_action"]["action"] == "request_human_handoff" and out["handoff"]["handoff_id"] != hid
    assert len(detail(client, auth, interview.claim_id)["handoffs"]) == 2


def test_emergency_guidance_does_not_depend_on_staffing(client, auth, interview):
    out = interview.run("yes", "I can't breathe")
    assert out["next_action"]["action"] == "emergency_stop"           # given in the same response, nobody had to accept
    sweep(client, 61)
    v = interview.view()
    assert v["handoff"]["status"] == "timed_out"
    assert v["next_action"]["action"] == "emergency_stop" and "911" in v["next_action"]["prompt_text"]   # not replaced


def test_duplicate_requests_create_one_handoff(client, auth, interview):
    interview.run("yes", "I want to talk to a person")
    for text in ["I want to talk to a person", "Get me a human", "Can I speak with an agent"]:
        out = interview.say(text)
        assert out["next_action"]["action"] == "wait_for_human"
    d = detail(client, auth, interview.claim_id)
    assert len(d["handoffs"]) == 1 and len(d["escalations"]) == 1
    assert len(d["escalations"][0]["evidence"]) >= 3                  # each request is kept as evidence


def test_caller_disconnect_fails_the_handoff(client, auth, interview):
    hid = interview.run("yes", "I need an interpreter")["handoff"]["handoff_id"]
    client.get(f"/api/v1/interview/sessions/{interview.sid}?heartbeat=true")      # browser was polling...
    client.post(f"/api/v1/staff/handoffs/{hid}/accept", headers=auth)
    assert sweep(client, 25) == [(hid, "failed")]                                  # ...then stopped
    d = detail(client, auth, interview.claim_id)
    h = d["handoffs"][0]
    assert h["status"] == "failed" and "disconnected" in h["transitions"][-1]["note"]
    assert d["escalations"][0]["status"] == "open"
    assert any(t["task_key"] == f"handoff:{hid}" and t["status"] == "open" for t in d["tasks"])
    assert client.post(f"/api/v1/staff/handoffs/{hid}/complete", headers=auth, json={"note": "done?"}).status_code == 409


def test_handoff_endpoints_require_staff_sign_in(client, interview):
    hid = interview.run("yes", "I want to talk to a person")["handoff"]["handoff_id"]
    assert client.get("/api/v1/staff/handoffs").status_code == 401
    assert client.post(f"/api/v1/staff/handoffs/{hid}/accept").status_code == 401
    assert client.post(f"/api/v1/staff/handoffs/{hid}/messages", json={"text": "hi"}).status_code == 401
