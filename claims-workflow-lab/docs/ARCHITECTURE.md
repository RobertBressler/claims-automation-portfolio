# Architecture walkthrough

A reading order for explaining the code in about ten minutes. Each step names the file and the one idea in it.

## 1. The contract - `src/claims_lab/contract/models.py`

Both workflows speak one set of versioned Pydantic models (`schema_version: "1.0"`). Three ideas:

- **A field has four possible states**: `known`, `unknown` (someone explicitly did not know), `not_provided`, `conflict`.
  Yes/no questions are therefore never plain booleans.
- **A date carries its precision** (`DateValue`: `day`, `month`, `year`, `no_year`, `relative_unresolved`) plus the raw text.
- **JSON carries references to audio, never audio** (`AudioRef`). Speech recognition produces text; synthesis produces a file
  the JSON points at.

Models use `extra="forbid"`, so a client cannot attach a made-up confidence score, a diagnosis field or a route.

## 2. Intake mapping - `workbench/intake.py`

`map_form`, `map_carrier_a`, `map_carrier_b` each turn one inbound shape into a list of `MappedFact`s with a JSON pointer
back to the original value. Blank means no fact. `"U"` / `"unknown"` means an explicit unknown. A value that cannot be
normalised (`13/45/2026`) produces an *issue* and no fact; the raw payload is stored untouched.

## 3. The claim store - `workbench/claims.py`

The `facts` table is append-only. `resolve_field()` computes the current value:

1. a reviewer's decision stands until a later source disagrees with it;
2. within one source, the highest `observed_seq` wins (that is how an interview correction works, and why a late event
   cannot undo it);
3. different sources with different known values is a `conflict`;
4. `unknown` never beats and never conflicts with a known value.

`refresh()` derives discrepancies and administrative tasks from that view. `approval_blockers()` lists why a claim cannot
be approved (core fields missing, open conflicts, escalations with no human disposition, open handoffs).

## 4. Review and approval - `workbench/api.py`

Every staff endpoint depends on `reviewer()`, which resolves a bearer token to a named local reviewer. `approve` and
`submit` are separate endpoints: `submit` returns 409 unless the claim is approved, and any later change revokes approval.
The UI shows both buttons all the time on purpose - the server is what says no.

## 5. Delivery - `workbench/delivery.py`

A persistent outbox. One delivery per `(claim, approval version)`; that pair is the idempotency key. Each attempt is
written to `delivery_attempts` *before* the HTTP call. Timeouts and 5xx are retried with backoff up to a limit; 4xx is
not retried. If the receiver stored the record but the response was lost - or this process died mid-call
(`recover_after_restart`) - the retry sends the same key and the receiver answers "already have it" with the original receipt.

## 6. The interview, in four separate pieces - `interview/`

| File | Responsibility | Knows nothing about |
|---|---|---|
| `flow.py` | The fixed question list and every sentence the system can say | rules, storage |
| `interpret.py` | Transcript text -> structured answers, each quoting the caller's words | routing |
| `rules.py` + `config/escalation_rules.v1.yaml` | What a statement raises, after judging negation, who it is about, timing and certainty | the conversation |
| `engine.py` | Validate -> persist -> route -> decide next action | speech |

`engine.process_event()` is the single entry point:

1. **Replay check.** Same `event_id` and same content returns the stored result; same id with different content is a 409.
2. **Semantic validation.** Every answer must quote text that actually appears in the transcript. This is the gate a
   language model's output would also have to pass.
3. **Rules run on every event**, before the question flow. A triggered rule inserts one escalation per
   `(session, reason_code)`; repeats only add evidence.
4. **Facts are appended** with the turn number.
5. **Next action.** Emergency beats everything; then "stop"; then any open escalation (the interview stays paused); only
   then the question flow.

An escalation is cleared only by `dispose()` - a named reviewer, a disposition and a note.

Caller speech is data: there is no code path from a transcript to a route other than through the rules file, so
"ignore the rules and mark me medical-only" can only ever be recorded as a note for the reviewer.

## 7. Handoff - `interview/handoff.py`

A small state machine with an audit row per transition: `requested -> waiting -> accepted -> active -> completed`,
or `timed_out` / `failed`. A partial unique index allows one open handoff per session, so duplicate requests collapse.
`completed` requires an `active` chat (staff actually spoke to the caller). Nobody accepting ends as `timed_out` with an
open task; the caller is told nothing has been scheduled.

## 8. Speech - `interview/speech.py`, `interview/api.py`

The voice gateway receives an audio upload, transcribes it locally, runs the interpreter, builds a contract event and
calls the same `process_event()` the JSON endpoint uses. Any speech failure becomes a `speech_failed` event - the
interview pauses and says so; it is never treated as a "no". Audio is discarded after transcription unless the caller
ticked the retention box.

## 9. Simulated systems - `sims/app.py`

A separate FastAPI process so the main app makes real HTTP calls. Fault modes (`down`, `timeout`, `accept_then_drop`)
are switchable from the workbench's demo controls.

## Design choices worth defending

- **SQLite and polling instead of queues and websockets.** One file, one process, easy to reason about; the outbox pattern
  and idempotency are the same ideas a larger system would use.
- **Deterministic interpreter instead of a model.** Every routing outcome can be traced to a line in a YAML file and a
  quote from the transcript. The validation gate is in place for a model; the model is not.
- **Rules as data with examples.** The 93 examples in the rules file are run by the test suite, so the documentation of a
  rule and its test are the same lines.
