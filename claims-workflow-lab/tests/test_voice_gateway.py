"""Voice gateway with a fake recogniser: audio in, contract event out, failures exposed."""
from claims_lab.interview.speech import SpeechError


def start(client, **kw):
    r = client.post("/api/v1/interview/sessions", json={"claimant_name": "Dana Sample", "acknowledge_synthetic": True, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def send(client, sid, speech, transcript, mode="microphone"):
    speech.next_transcript = transcript
    r = client.post(f"/api/v1/interview/sessions/{sid}/audio", files={"audio": ("turn.webm", b"fake-audio-bytes", "audio/webm")},
                    data={"input_mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def test_session_requires_synthetic_acknowledgement(client):
    assert client.post("/api/v1/interview/sessions", json={"acknowledge_synthetic": False}).status_code == 422
    assert client.post("/api/v1/interview/sessions", json={}).status_code == 422


def test_audio_turn_becomes_a_contract_event_without_raw_audio(client, speech):
    s = start(client)
    assert s["next_action"]["audio_ref"]["kind"] == "synthesized_prompt"
    out = send(client, s["session_id"], speech, {"text": "Yes."})
    ev = out["event"]
    assert ev["event_type"] == "caller_control" and ev["payload"]["control"] == "yes" and ev["source"]["component"] == "voice-gateway"
    t = ev["payload"]["transcript"]
    assert t["input_mode"] == "microphone" and t["stt"]["model"] == "fake-stt"
    assert t["audio_ref"]["kind"] == "caller_audio_not_retained" and t["audio_ref"].get("url") is None and len(t["audio_ref"]["sha256"]) == 64
    assert "fake-audio-bytes" not in str(out)                           # JSON carries references, never audio
    assert out["result"]["next_action"]["audio_ref"]["url"].endswith(".wav")
    assert {"stt_ms", "interpret_ms", "route_and_persist_ms", "tts_ms", "total_ms"} <= set(out["timings"])


def test_audio_is_not_retained_by_default_and_is_when_opted_in(client, speech, settings):
    s = start(client)
    send(client, s["session_id"], speech, {"text": "Yes."})
    assert not settings.recordings_dir.exists()
    s2 = start(client, retain_audio=True)
    out = send(client, s2["session_id"], speech, {"text": "Yes."})
    ref = out["event"]["payload"]["transcript"]["audio_ref"]
    assert ref["kind"] == "caller_audio_retained"
    files = list((settings.recordings_dir / s2["session_id"]).iterdir())
    assert len(files) == 1 and files[0].read_bytes() == b"fake-audio-bytes"


def test_speech_failure_pauses_and_is_not_a_negative_answer(client, speech, auth):
    s = start(client)
    sid = s["session_id"]
    send(client, sid, speech, {"text": "Yes."})                          # now on the missed-work question
    out = send(client, sid, speech, SpeechError("speech_to_text", "model crashed"))
    assert out["event"]["event_type"] == "speech_failed" and out["event"]["payload"]["failure"]["error"] == "model crashed"
    assert out["result"]["session_state"] == "paused_speech_failure" and out["result"]["next_action"]["action"] == "pause_speech_failure"
    assert "nothing was recorded as an answer" in out["result"]["next_action"]["prompt_text"]
    d = client.get(f"/api/v1/claims/{s['claim_id']}", headers=auth).json()
    assert next(f for f in d["fields"] if f["field"] == "missed_work")["status"] == "not_provided"
    assert any(t["kind"] == "speech_failure" for t in d["timeline"])
    # a second failure in a row is escalated to a person
    out = send(client, sid, speech, SpeechError("audio_decode", "bad container"))
    assert out["result"]["routing"]["open_escalations"] == ["COMM_REPEATED_SPEECH_FAILURE"]
    assert out["result"]["next_action"]["action"] == "request_human_handoff"


def test_recovery_after_one_speech_failure(client, speech):
    s = start(client)
    sid = s["session_id"]
    send(client, sid, speech, {"text": "Yes."})
    send(client, sid, speech, SpeechError("speech_to_text", "blip"))
    out = send(client, sid, speech, {"text": "No, I have not missed any work."})
    assert out["result"]["session_state"] == "confirming"


def test_uncertain_transcription_is_not_interpreted(client, speech, auth):
    s = start(client)
    sid = s["session_id"]
    send(client, sid, speech, {"text": "Yes."})
    out = send(client, sid, speech, {"text": "No I have not missed any work", "uncertain": True, "avg_logprob": -1.3, "no_speech_prob": 0.7})
    assert out["event"]["event_type"] == "utterance_captured" and out["event"]["payload"]["answers"] == []
    assert out["result"]["next_action"]["action"] == "clarify_answer" and out["result"]["next_action"]["prompt_text"].startswith("Sorry, I didn't catch")
    d = client.get(f"/api/v1/claims/{s['claim_id']}", headers=auth).json()
    assert next(f for f in d["fields"] if f["field"] == "missed_work")["status"] == "not_provided"
    assert out["result"]["routing"]["route"] == "potentially_medical_only_pending_review"     # not a risk classification
    send(client, sid, speech, {"text": "mumble", "uncertain": True})
    out = send(client, sid, speech, {"text": "mumble", "uncertain": True})
    assert out["result"]["routing"]["open_escalations"] == ["COMM_UNRESOLVED_ANSWER"]


def test_uncertain_transcript_is_still_screened_for_emergencies(client, speech):
    s = start(client)
    out = send(client, s["session_id"], speech, {"text": "I can't breathe", "uncertain": True})
    assert out["result"]["next_action"]["action"] == "emergency_stop"


def test_low_probability_can_triggers_clarification(client, speech):
    s = start(client)
    sid = s["session_id"]
    send(client, sid, speech, {"text": "Yes."})
    out = send(client, sid, speech, {"text": "I can work.", "low_probability_words": ["can"]})
    cl = out["event"]["payload"]["clarifications"][0]
    assert cl["topic"] == "work_capacity" and "low probability" in cl["reason"]
    assert out["result"]["next_action"]["question_id"] == "work_capacity"
    assert out["result"]["routing"]["open_escalations"] == []            # nothing assumed either way


def test_hearing_cannot_work_errs_on_the_side_of_review(client, speech):
    s = start(client)
    sid = s["session_id"]
    send(client, sid, speech, {"text": "Yes."})
    out = send(client, sid, speech, {"text": "I can't work.", "low_probability_words": ["can't"]})
    assert out["result"]["routing"]["open_escalations"] == ["WORK_ABSENCE"]


def test_empty_recognition_is_silence_and_empty_upload_is_a_failure(client, speech):
    s = start(client)
    out = send(client, s["session_id"], speech, {"text": ""})
    assert out["event"]["event_type"] == "silence_detected"
    r = client.post(f"/api/v1/interview/sessions/{s['session_id']}/audio", files={"audio": ("t.webm", b"", "audio/webm")})
    assert r.json()["event"]["event_type"] == "speech_failed"


def test_tts_failure_is_exposed_and_text_still_delivered(client, speech):
    s = start(client)
    speech.tts_fails = True
    out = client.post(f"/api/v1/interview/sessions/{s['session_id']}/text", json={"text": "yes"}).json()
    na = out["result"]["next_action"]
    assert na["audio_ref"] is None and "synthesiser unavailable" in na["tts_error"] and na["prompt_text"]


def test_fixture_mode_is_labelled(client, speech):
    s = start(client)
    out = send(client, s["session_id"], speech, {"text": "Yes."}, mode="fixture_audio")
    t = out["event"]["payload"]["transcript"]
    assert t["input_mode"] == "fixture_audio" and t["audio_ref"]["kind"] == "synthetic_fixture"


def test_caller_view_does_not_expose_staff_detail(client, speech):
    s = start(client)
    client.post(f"/api/v1/interview/sessions/{s['session_id']}/text", json={"text": "I blacked out"})
    v = client.get(f"/api/v1/interview/sessions/{s['session_id']}").json()
    assert "escalations" not in v and v["handoff"]["status"] == "waiting"


# ---------------------------------------------------------------- text-only mode
def test_text_only_mode_runs_the_interview_without_speech(settings, sim):
    from fastapi.testclient import TestClient
    from claims_lab.app import create_app
    settings.speech = "off"
    with TestClient(create_app(settings)) as c:
        h = c.get("/api/v1/health").json()
        assert h["speech_enabled"] is False and "text-only" in h["speech_disabled_reason"]
        s = c.post("/api/v1/interview/sessions", json={"acknowledge_synthetic": True}).json()
        assert s["next_action"]["audio_ref"] is None and "tts_error" not in s["next_action"]
        out = c.post(f"/api/v1/interview/sessions/{s['session_id']}/text", json={"text": "yes"}).json()
        assert out["result"]["next_action"]["question_id"] == "missed_work" and out["result"]["next_action"]["audio_ref"] is None
        r = c.post(f"/api/v1/interview/sessions/{s['session_id']}/audio", files={"audio": ("t.webm", b"x", "audio/webm")})
        assert r.status_code == 503 and "Type your answer" in r.json()["detail"]
        # the refused upload was not recorded as an answer, a failure, or a turn
        assert c.get(f"/api/v1/interview/sessions/{s['session_id']}").json()["last_seq"] == 1
