# API walkthrough

With the app running (`./lab start`), interactive documentation is at <http://127.0.0.1:8741/docs> and the simulators'
at <http://127.0.0.1:8742/docs>. JSON Schema and OpenAPI files are in `schemas/`; request/response pairs produced by the
real engine are in `examples/`. The commands below were run against the app as written.

Note: port 8742 is only reachable when running without Docker; in the Docker setup it is internal to the container.

```bash
B=http://127.0.0.1:8741/api/v1
J='content-type: application/json'
```

## Workflow A

```bash
# 1. Send a report in a SIMULATED carrier format (no sign-in: this is the inbound feed)
curl -s $B/intake/carrier/sim-carrier-a -H "$J" -d @fixtures/carrier_a/routine_back_strain.json
# -> {"claim_id":"CLM-...","duplicate":false,"facts_recorded":12,"issues":[],"policy_lookup":"match_found",...}

# 2. A second source describes the same claim differently
curl -s "$B/intake/carrier/sim-carrier-b?claim_id=CLM-..." -H "$J" -d @fixtures/carrier_b/conflicting_date_same_worker.json
# -> "open_discrepancies":["date_of_injury","date_reported","incident_description"]

# 3. Sign in as a local reviewer
TOKEN=$(curl -s $B/auth/login -H "$J" -d '{"reviewer_id":"r.alvarez","demo_pin":"demo-1234"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
A="Authorization: Bearer $TOKEN"

# 4. Read the claim: fields with history and evidence, discrepancies, tasks, blockers, timeline
curl -s $B/claims/CLM-... -H "$A"

# 5. Submitting before approval is refused by the server
curl -s -X POST $B/claims/CLM-.../submit -H "$A"          # 409 {"error":"claim has not been approved for submission",...}

# 6. Resolve a discrepancy, approve explicitly, submit
curl -s $B/claims/CLM-.../discrepancies/1/resolve -H "$A" -H "$J" -d '{"accept_fact_id":5,"note":"Employer confirmed the 3rd"}'
curl -s $B/claims/CLM-.../approve -H "$A" -H "$J" -d '{"confirm":true,"note":"Reviewed"}'
curl -s -X POST $B/claims/CLM-.../submit -H "$A"          # {"delivery_id":"DLV-...","status":"pending","created":true}

# 7. What the SIMULATED claims system actually holds
curl -s http://127.0.0.1:8742/sim/claims-system/v1/fnol
```

## Workflow B - the event contract

The voice gateway normally builds these events from audio. You can post them directly:

```bash
SID=$(curl -s $B/interview/sessions -H "$J" -d '{"claimant_name":"Dana Sample","acknowledge_synthetic":true}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["session_id"])')
```

`work_status_updated` (see `examples/04_work_status_updated_escalates.request.json`):

```json
{
  "schema_version": "1.0",
  "event_id": "evt-example-0004",
  "session_id": "SES-...",
  "event_type": "work_status_updated",
  "turn_seq": 2,
  "occurred_at": "2026-11-30T15:00:04Z",
  "source": {"component": "voice-gateway", "version": "0.1.0", "stt_model": "faster-whisper small.en int8 cpu", "interpreter": "deterministic-patterns 1"},
  "payload": {
    "question_id": "reduced_hours",
    "transcript": {"text": "Actually I am using vacation days this week.", "input_mode": "microphone",
                   "audio_ref": {"kind": "caller_audio_not_retained", "sha256": "...", "duration_ms": 2100}},
    "answers": [{"field": "paid_leave_used", "state": "known", "value": true, "certainty": "stated",
                 "evidence": [{"kind": "transcript", "ref": "SES-...#turn", "quote": "i am using vacation days this week"}]}]
  }
}
```

The server validates and stores it, applies the rules, and answers with the next action:

```json
{
  "replayed": false, "late": false,
  "applied_answers": [{"field": "paid_leave_used", "applied": true, "reason": "recorded"}],
  "routing": {"rule_version": "2026.11.30-demo.1", "route": "human_review",
              "signals": [{"reason_code": "ABSENCE_WITH_CONTINUED_PAY", "priority": "review", "outcome": "triggered", "...": "..."}],
              "open_escalations": ["ABSENCE_WITH_CONTINUED_PAY"]},
  "handoff": {"handoff_id": "HO-...", "status": "waiting", "channel": "local_text_chat"},
  "next_action": {"action": "request_human_handoff", "prompt_text": "I'm pausing the automated questions so a person can help with this. ..."},
  "session_state": "paused_escalated"
}
```

Next actions: `ask_question`, `confirm_answer`, `clarify_answer`, `repeat_question`, `request_human_handoff`,
`wait_for_human`, `emergency_stop`, `pause_speech_failure`, `end_interview`.

Behaviour worth showing:

| Do this | Result |
|---|---|
| Post the same event again | `200`, same body, `"replayed": true`; no new facts, tasks or handoffs |
| Re-use the `event_id` with different content | `409` |
| Post an event with a lower `turn_seq` than one already processed | `"late": true`; the answer is kept in history but `applied: false` |
| Quote text that is not in the transcript | `422` "evidence quote ... does not appear in the transcript" |
| Add `"confidence": 0.97` or a `route` | `422` (unknown properties are forbidden) |

## Voice gateway

| Endpoint | Purpose |
|---|---|
| `POST /interview/sessions/{id}/audio` | multipart audio (`input_mode` = `microphone` or `fixture_audio`); returns the event it built, the result, the recogniser's metadata and timings |
| `POST /interview/sessions/{id}/text` | typed fallback - skips speech recognition |
| `POST /interview/sessions/{id}/silence` | the browser heard nothing |
| `GET /interview/sessions/{id}?heartbeat=true` | caller view and liveness |
| `GET /voice/tts/{key}.wav` | synthesised prompt audio |

## Staff handoff

`GET /staff/handoffs`, `POST /staff/handoffs/{id}/accept`, `.../messages`, `.../complete`, and
`POST /staff/escalations/{id}/disposition` with `handled_by_staff`, `resume_automation_approved` or `no_action_needed` and a note.
