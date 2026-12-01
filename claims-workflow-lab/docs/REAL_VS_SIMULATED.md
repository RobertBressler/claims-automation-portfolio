# What is real and what is simulated

## Real, working, and tested in this repository

| Capability | How it was verified |
|---|---|
| Speech-to-text (faster-whisper `small.en`, int8, CPU) | 9 real-audio tests; 12 audio scenarios; microphone path in Chrome via a fake capture device |
| Text-to-speech (Kokoro v1.0 through `kokoro-onnx`, CPU) | Generated WAVs transcribe back; audio element plays to the end in Chrome |
| Mapping two different inbound JSON formats to one canonical model | `tests/test_intake.py` |
| Unknown vs false vs not provided; partial dates; unparseable values kept raw | `tests/test_intake.py` |
| Conflict detection across sources; corrections kept as history | `tests/test_intake.py`, `tests/test_interview_events.py` |
| Reviewer identity, corrections, explicit approval, server-side enforcement | `tests/test_review_delivery.py`, browser check |
| Delivery over HTTP with timeouts, bounded retries, idempotency, restart recovery | `tests/test_review_delivery.py` against a real local HTTP server |
| Replay-safe, order-safe interview events | `tests/test_interview_events.py` |
| Versioned escalation rules with 93 executable examples | `tests/test_rules.py` |
| Persistent escalations cleared only by a human disposition | `tests/test_interview_events.py` |
| Human handoff by local text chat between two browser sessions | `tests/test_handoff.py`, browser check |

Speech is an optional install: without it the same interview runs as typed text (`CLAIMS_LAB_SPEECH=off`).

## Simulated (clearly labelled in code, UI and API docs)

| Thing | Reality |
|---|---|
| "SIM-CARRIER-A" (Northfield Mutual A1) and "SIM-CARRIER-B" (Harbor TPA harbor.fnol/2) | Invented formats. Not any real carrier's or vendor's specification. |
| Policy lookup API | A local process with four fictional employers. "No match" and "unavailable" say nothing about coverage. |
| Claims-system API ("FNOL v1") | A local process that stores what it receives. Our JSON is **not** claimed to be accepted by any real carrier system; the project shows mapping to one documented, simulated receiver. |
| Reviewers and sign-in | Two fictional people with public demo PINs. It attributes and enforces actions; it is not an authentication system. |
| Callers | Text typed by the developer, or Kokoro-generated speech. No real claimant, no real medical data. |
| Microphone in automated checks | Chrome's fake capture device playing a synthetic recording. |
| Staff availability | "Nobody accepted within 60 seconds" stands in for an unstaffed queue. |

## Not implemented

- **Telephone anything.** No call, transfer, SMS, voicemail or carrier line. No Twilio. The handoff is a local text chat
  and is described that way everywhere. A telephone transfer adapter is *unbuilt and untested*.
- **Live-audio staff takeover.** Staff take over by text only.
- **Language-model extraction.** The interpreter is deterministic patterns. The contract and the server-side validation
  (every answer must quote the transcript; unknown fields, wrong types and extra properties such as confidence scores are
  rejected) are what a model-backed extractor would have to satisfy; that integration was not built.
- **Amending a delivered record**, multi-user concurrency controls, real authentication, encryption at rest, retention policy.

## Dependencies and caches

Everything the app writes is under `var/` in the project (SQLite files, logs, pid files, prompt-audio cache, optional
recordings, speech models under `var/models`). The only thing outside the project is uv's standard package cache
(`~/.cache/uv`) and uv-managed Python (`~/.local/share/uv`). The system Hugging Face cache is not used: `HF_HOME` is
pointed at `var/models/hf`.

Component choices made after trying them here:

- `faster-whisper` `base.en` and `small.en` both transcribed a test sentence correctly on CPU (about 0.3 s and 0.6 s);
  `small.en` is the default. This was a smoke comparison, not an accuracy evaluation.
- Kokoro is used through `kokoro-onnx` (ONNX Runtime) rather than the PyTorch package, to avoid installing PyTorch. No other TTS engine was evaluated.
- `av` is pinned below 19 because faster-whisper 1.2.1 calls an argument PyAV 19 removed.
