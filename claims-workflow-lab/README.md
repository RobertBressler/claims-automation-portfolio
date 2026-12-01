# Claims Workflow Lab

Developed by Robert Bressler, an insurance professional with 16 years of workers’ compensation claims experience and a technical focus on software development, systems integration, and intelligent workflow automation.

> **Synthetic demo.** Every claim, caller, employer, reviewer and "carrier" in this repository is fictional.
> The carrier formats, the policy API and the claims system are simulators written for this project.
> Nothing here makes a coverage, compensability, benefit or medical decision, and none of it has been
> reviewed for live use. It is a portfolio demonstration, not a commercial product.

This project lives in the `claims-workflow-lab/` folder of the portfolio repository and is independent of the other
two projects: its own dependencies, lock file, tests and CI workflow. Every command below is run from this folder.
To run all three projects together in Docker, see the repository's root README.

**Contents:** [Problem](#the-problem) - [Solution](#the-solution) - [Architecture](#architecture) - [Data flow](#data-flow) -
[Stack and decisions](#stack-and-engineering-decisions) - [Install](#install-and-configure) - [Five-minute demo](#five-minute-demonstration) -
[Tests](#tests) - [Screenshots](#screenshots) - [Measured results](#measured-results) - [Limitations](#known-limitations) -
[Security and privacy](#security-and-privacy) - [Human oversight](#human-oversight-and-escalation-boundaries)

## The problem

Intake is where a medical-only report quietly turns out to involve lost time, restrictions or something
more serious. The expensive failures are ordinary ones: "unknown" stored as "no", a later correction
overwritten by an earlier answer, a lookup outage read as "no policy", a record submitted twice after a
timeout, or an automated script that keeps asking routine questions after the caller has said something
that needs a person. This project shows one concrete way to prevent each of those, in code small enough
to read in an afternoon.

## The solution

Two intake workflows share one versioned JSON contract and one claim model:

| | Workflow A - intake and exception workbench | Workflow B - voice interview |
|---|---|---|
| Input | A web form, a JSON API, and two different (simulated) carrier formats | Spoken answers (microphone or synthetic recordings), or typed text |
| Core idea | Never overwrite: every value keeps its source, its evidence and its history | Re-check routing after every answer; a concern pauses the interview at once |
| Human control | A named reviewer accepts or corrects, then explicitly approves | A staff member takes over by text chat; only a documented disposition clears an escalation |
| Output | Approved record delivered once to a simulated claims system | Structured facts with transcript evidence, in the same claim model |

Points the project is built to show:

- **Speech-to-text and text-to-speech integration.** Local, CPU-only faster-whisper and Kokoro; optional, with an identical typed fallback.
- **Structured claims intake.** Unknown, "no" and "not provided" are different values; partial dates and unparseable values are kept raw; conflicting sources are surfaced, not merged.
- **Medical-only workflows.** An intake stays "potentially medical-only - pending human review" until a person decides; the system never classifies a claim itself.
- **Lost-time escalation.** Missed work, restrictions, reduced earnings and indirect statements (for example "I am using vacation days") pause automation and request a person; the rules are a versioned YAML file with 93 examples the tests execute. Any reported missed work is escalated for a person to assess against the jurisdiction's waiting period; the lab does not compute waiting periods or benefit entitlement.
- **Human-in-the-loop decisions.** Approval, correction and escalation clearing are named-person actions enforced on the server.
- **Structured data export.** An approved claim is delivered once (idempotency key, bounded retries) as JSON to a simulated claims-system API; JSON Schema and OpenAPI are generated in `schemas/`.

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    C[Caller page<br/>mic / fixtures / chat]
    S[Staff workbench<br/>queue / evidence / approval / chat]
  end
  subgraph App["FastAPI app :8741 (loopback)"]
    VG[Voice gateway<br/>STT -> interpreter -> event]
    EN[Interview engine<br/>validate, persist, route, next action]
    RU[(escalation_rules.v1.yaml)]
    WB[Workbench API<br/>intake mappers, facts, review]
    OB[Delivery outbox<br/>retries + idempotency]
    DB[(SQLite<br/>append-only facts, events, audit)]
  end
  subgraph Speech["Local speech (CPU, optional)"]
    W[faster-whisper]
    K[Kokoro ONNX]
  end
  subgraph Sim["SIMULATED systems :8742"]
    P[Policy lookup API]
    CS[Claims-system API]
  end
  C -- audio / text --> VG
  VG <--> W
  VG -- "contract event (JSON)" --> EN
  EN --> RU
  EN -- "next action + audio ref" --> C
  K --> VG
  S <--> WB
  S <-- handoff chat --> EN
  EN --> DB
  WB --> DB
  WB --> P
  WB --> OB --> CS
```

```
src/claims_lab/
  contract/models.py   versioned Pydantic models shared by both workflows (the JSON contract)
  workbench/           Workflow A: intake mappers, claim store, review API, delivery outbox
  interview/           Workflow B: question flow, interpreter, rules engine, event engine, handoff, speech
  sims/                SIMULATED policy API and claims-system API (separate process)
  static/              plain HTML/CSS/JS, no build step
config/escalation_rules.v1.yaml   human-readable routing rules with executable examples
fixtures/              synthetic carrier payloads and synthetic audio
schemas/  examples/    generated JSON Schema, OpenAPI, and worked request/response pairs
```

## Data flow

```mermaid
flowchart TD
  A[Carrier A / Carrier B JSON, web form] --> M[Intake mapper -> canonical claim facts<br/>value + status + source + evidence]
  V[Caller speech or text] --> T[Speech-to-text -> transcript]
  T --> I[Interpreter: answers must quote the transcript]
  I --> R{Escalation rules v1<br/>after every answer}
  R -- "concern or emergency" --> H[Pause + handoff request / emergency instruction]
  H --> D[Staff text chat, documented disposition]
  R -- "no concern" --> N[Next question -> text-to-speech]
  M --> F[(Claim store: append-only facts, audit trail)]
  I --> F
  D --> F
  F --> C{Conflicts, missing fields,<br/>open escalations?}
  C -- yes --> W[Reviewer corrects / resolves]
  W --> C
  C -- no --> P[Named reviewer approves]
  P --> O[Delivery outbox: idempotency key, retries]
  O --> S[(Simulated claims system)]
  S --> X[Receipt + delivery history]
```

## Stack and engineering decisions

Python 3.12, FastAPI, Pydantic 2, SQLite, httpx, plain HTML/CSS/JS (no build step). Speech (optional): faster-whisper `small.en` (int8, CPU) and Kokoro through `kokoro-onnx`.

- **One contract, two workflows.** Both feed the same Pydantic models; JSON Schema and OpenAPI are generated and a test fails if they drift.
- **Append-only facts.** Corrections add history rather than overwrite; each value carries its source and evidence.
- **Deterministic interpretation, no language model.** Regex rules with simple negation, subject and timing handling. The server rejects any extracted answer that does not quote the transcript, which is the gate a model-backed extractor would have to pass.
- **Server-side enforcement.** Approval and submission rules are checked on the server, not in the UI.
- **Idempotent delivery.** Timeouts, a lost response and a restart mid-delivery all end with exactly one record at the receiver.
- **Local-only speech, CPU.** No cloud services, accounts or API keys. Chosen over PyTorch Kokoro to avoid a large dependency.

More: [architecture walkthrough](docs/ARCHITECTURE.md) - [API walkthrough](docs/API_WALKTHROUGH.md) -
[real vs simulated](docs/REAL_VS_SIMULATED.md) - [test results](docs/TEST_RESULTS.md) -
[emergency wording sources](docs/EMERGENCY_WORDING_SOURCES.md) - [60-second demo script](docs/DEMO-SCRIPT-60S.md) -
[requirements, models and troubleshooting](docs/REQUIREMENTS_AND_TROUBLESHOOTING.md).

## Install and configure

**No API keys, accounts or paid services.** Tested on Linux x86-64 with Python 3.12 (installed by `uv`), Chrome for the browser check. macOS and WSL2 are untested. Full requirements, model licences and troubleshooting: [docs/REQUIREMENTS_AND_TROUBLESHOOTING.md](docs/REQUIREMENTS_AND_TROUBLESHOOTING.md). Prerequisites: `git`, `bash`, [`uv`](https://docs.astral.sh/uv/) 0.11 or newer; setup needs internet access for packages.

### Text-only path (start here)

Skips the speech packages and 0.8 GB of models; the interview is typed. Rules, routing, handoff, workbench and delivery are identical.

```bash
git clone <repository-url>
cd <repository folder>/claims-workflow-lab

./lab setup --text-only
CLAIMS_LAB_SPEECH=off ./lab start      # app http://127.0.0.1:8741, simulators http://127.0.0.1:8742
./lab seed                             # load five fictional reports
./lab test                             # fast suite; no speech needed
./lab stop
```

The caller page shows a "Text-only mode" notice and disables the microphone and fixture buttons.

### Optional: speech

```bash
./lab setup      # speech packages, then downloads Whisper and Kokoro models into var/models (needs curl)
./lab start      # wait for "speech_ready": true in ./lab status
```

Models are fetched once (about 0.8 GB). Run without `CLAIMS_LAB_SPEECH=off` to enable speech.

### Commands

| Command | What it does |
|---|---|
| `./lab setup [--text-only]` | Install locked dependencies (and speech models). Safe to re-run. |
| `./lab start` / `stop` / `restart` / `status` | Run the app and simulators in the background (pid files and logs in `var/`). |
| `./lab seed` | Post five fictional reports. Re-running does not duplicate them. |
| `./lab reset` | **Deletes all local demo data** (claims, sessions, audit trail, simulator records, recordings, logs). Keeps models. |
| `./lab test` | 212 fast tests, no speech models. |
| `./lab test-audio` / `./lab scenarios` | 9 real-speech tests / 12 audio scenarios (full setup; scenarios rewrites `docs/measurements/audio_scenarios.*`). |
| `./lab browser-check` | 25 checks in headless Chrome against the running app (needs speech, Chrome and ffmpeg; rewrites screenshots). |
| `./lab fixtures` / `./lab schemas` | Regenerate synthetic audio (ffmpeg) / JSON Schema, OpenAPI and examples. |

`rm -rf .venv var` removes everything the project created.

### Configuration

Optional environment variables, also read from a `.env` file ([`.env.example`](.env.example)). None is a secret.

| Variable | Default | Meaning |
|---|---|---|
| `CLAIMS_LAB_APP_PORT` / `CLAIMS_LAB_SIM_PORT` | `8741` / `8742` | Ports; both bind to `127.0.0.1`. |
| `CLAIMS_LAB_SPEECH` | `auto` | `off` forces the text-only demo. |
| `CLAIMS_LAB_STT_MODEL` | `small.en` | faster-whisper model; only `small.en` tested end to end. |
| `CLAIMS_LAB_STT_THREADS` | up to 8 | CPU threads for recognition. |
| `CLAIMS_LAB_TTS_VOICE` | `af_heart` | Kokoro voice. |
| `CLAIMS_LAB_HANDOFF_ACCEPT_TIMEOUT_S` | `60` | How long a handoff waits for staff. |
| `CLAIMS_LAB_MODELS_DIR` / `CLAIMS_LAB_DATA_DIR` | `./var/models` / `./var` | Where models and data live. |

### URLs and demo sign-in

| URL | What |
|---|---|
| <http://127.0.0.1:8741/> | Home |
| <http://127.0.0.1:8741/workbench> | Staff workbench (Workflow A, and the staff side of handoffs) |
| <http://127.0.0.1:8741/interview> | Caller voice interview (Workflow B) |
| <http://127.0.0.1:8741/docs> | API documentation (OpenAPI) |
| <http://127.0.0.1:8742/docs> | SIMULATED policy and claims-system APIs |

**Demo sign-in for the workbench:** reviewer `r.alvarez`, PIN `demo-1234` (type all of it, including `demo-`).
A second reviewer is `t.okafor` / `demo-5678`. These are fictional people with deliberately public PINs from
`config/reviewers.demo.yaml`; the sign-in exists so every review action is attributed and enforced on the server.
It is not an authentication system. The caller page needs no sign-in.

### Voice, microphone and HTTPS

- Browsers only allow microphone access on **`http://localhost` / `http://127.0.0.1` or over HTTPS**. Opening the app
  by a plain-HTTP network address will show an explanatory error instead of a permission prompt.
- On the caller page press **Turn microphone on** and allow the browser prompt. Nothing is recorded until recording
  starts, and audio is discarded after transcription unless you tick the retention box (synthetic test audio only).
- No microphone? Use **Play & send fixture** (synthetic recordings shipped in `fixtures/audio/`) or type.
- Headphones are recommended if "Let me interrupt the voice by speaking" is ticked; otherwise the speakers can
  trigger it.

To use the microphone from **another computer**, keep the app on loopback and either forward the port over SSH:

```bash
ssh -N -L 8741:127.0.0.1:8741 user@host      # then browse to http://localhost:8741/interview on your computer
```

or serve the app over HTTPS (for example through a TLS-terminating reverse proxy) so the browser treats the page as a
secure context. The simulators on port 8742 never need to be exposed; the app reaches them on loopback.

## Five-minute demonstration

Text-only is enough for steps 1-3 and 5. Start from a known state (**this deletes existing demo data**): `./lab reset && ./lab start && ./lab seed`. Sign in to the workbench as `r.alvarez` / `demo-1234`.

1. **Conflict, correction, approval (about 2 min).** Open the *Dana Sample* claim showing "3 conflict(s)". Two simulated carrier feeds disagree on the date of injury; both values, sources and original payloads are shown. Press **Submit** first and watch the server refuse. Use **Accept this value** (with a note) on each conflict, then **Approve**, then **Submit**; read the delivery history and receipt. Note "Work restrictions" stays *unknown*, not *no*.
2. **Lost response (1 min).** In **Demo controls** choose "accept, then lose the response", enter `1`, **Apply**. Approve and submit another claim (for example *Avery Placeholder*). The first attempt times out although the simulator stored the record; the retry reuses the idempotency key and the simulator still holds exactly one record.
3. **Interview with staff takeover (2 min).** Open `/interview` in a second window, tick the box, **Start**. Answer "yes" by typing (or send fixture `say_yes` with speech on). At the missed-work question type "I have not missed work because I am using vacation days" (fixture `vacation_days`). The interview pauses immediately and records missed work as *unknown*. In the workbench open the handoff, **Accept**, and chat both ways; then record a disposition to close the escalation.
4. **Emergency path (speech or text).** In a new session send fixture `cant_breathe` (or type "I can't breathe"): the emergency instruction appears at once without waiting for staff and says nobody has been sent.
5. **Reset** with `./lab reset` when finished.

A shorter spoken version: [docs/DEMO-SCRIPT-60S.md](docs/DEMO-SCRIPT-60S.md); a longer one: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

## Tests

```bash
./lab test                              # 212 fast tests (text-only setup is enough)
./lab test-audio                        # 9 real-speech tests (full setup)
./lab scenarios                         # 12 audio scenarios (full setup)
./lab start && ./lab browser-check      # 25 browser checks (full setup, Chrome, ffmpeg)
```

CI (`.github/workflows/claims-workflow-lab.yml` at the repository root) runs the fast suite without speech packages; a separate workflow scans the full history for secrets. Coverage and detail: [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md).

## Screenshots

Captured from the running app with synthetic data by `./lab browser-check`.

| Staff workbench: approved claim, evidence, delivery receipt, audit trail | Caller interview |
|---|---|
| ![Workbench claim delivered](docs/screenshots/workbench_claim_delivered.png) | ![Caller interview](docs/screenshots/caller_interview.png) |
| **Caller waiting for staff** | **Staff handoff chat** |
| ![Caller handoff waiting](docs/screenshots/caller_handoff_waiting.png) | ![Staff handoff chat](docs/screenshots/staff_handoff_chat.png) |

![Caller side of staff chat](docs/screenshots/caller_staff_chat.png)

## Measured results

From runs on 2026-11-30 (see [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md) and `docs/measurements/`): `./lab test` 212 passed; `./lab test-audio` 9 passed; `./lab scenarios` 12 of 12 (42 caller turns); browser check 25 of 25. Synthetic inputs only; this does not show accuracy with real callers.

Observed with the synthetic recordings in `fixtures/audio/` (`./lab scenarios`, 42 caller turns, CPU only).
"Response" is from the audio upload arriving to the transcript, routing, next action and reply audio being ready;
it excludes network and playback.

| Machine | Speech-to-text per turn | First synthesis of a prompt | Response (median / p90 / max) |
|---|---|---|---|
| Development host, 24 CPU threads | median 0.57 s, max 0.82 s | median 0.73 s, max 2.9 s | 0.95 s / 1.8 s / 3.5 s |
| Clean Debian 13 container pinned to 4 cores | median 2.0 s, max 2.4 s | median 4.5 s, max 15 s | 4.5 s / 8.5 s / 16 s |

On four cores the voice demo works but is slow: start-up warm-up took about two minutes, and a reply that needs a
newly synthesised prompt takes several seconds. The four-core run shared its host with other work, so treat it as a
rough lower bound rather than a benchmark. Peak memory for the whole container was 3.3 GB.

Repeated prompts are served from a cache, and the fixed prompts (including both emergency instructions) are
synthesised at start-up. These figures describe clean computer-generated speech on these two setups only.

Of 38 clean synthetic turns, 36 were transcribed word-for-word. One of the two exceptions was a recognition error: "No, nothing else." was heard as "know nothing else."

## Known limitations

Simulated - labelled as such in the code, the UI and the API documentation:

- **Both "carrier" formats** (`sim-carrier-a`, `sim-carrier-b`) are invented for this project. They are not any real
  carrier's or vendor's specification.
- **The policy lookup API** is a local process with four fictional employers. "No match" and "unavailable" say
  nothing about coverage.
- **The claims-system API** is a local process that stores what it receives. This JSON is not claimed to be accepted
  by any real carrier system.
- **Reviewers, callers and claims** are fictional. Automated audio tests use computer-generated speech.

Limitations of the prototype:

- **Interpretation is deterministic pattern matching, not a language model.** The server-side rule that every extracted
  answer must quote the transcript is the gate a model would have to pass; no model is integrated. English only.
- **Rules are regular expressions** with simple handling of negation, who a statement is about, timing and uncertainty.
  They miss paraphrases and can misfire.
- **Emergency handling is not triage.** Keyword rules trigger a short instruction to call emergency services. Any live
  use would need clinical and carrier review.
- **The human handoff is a local text chat between two browser sessions.** There is **no telephone integration**: no
  calls, transfers, SMS or voicemail, and no live-audio takeover. None of that is implemented or tested.
- **Speech was tested only on clean synthetic English.** No real voices, accents, telephone audio or noisy rooms.
- **Demo-grade plumbing:** public PINs, no TLS of its own, one process, SQLite, polling; a delivered claim cannot be amended.

Full detail: [docs/REAL_VS_SIMULATED.md](docs/REAL_VS_SIMULATED.md) and [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md).

## Security and privacy

- All data is synthetic; the UI says so, and the caller page warns against entering real information.
- Everything runs on `127.0.0.1`; speech recognition and synthesis run locally. No data leaves the machine and no external service is called.
- Caller audio is discarded after transcription unless the retention box is ticked (synthetic test audio only). Audio is never placed in the JSON contract.
- Staff sign-in uses two fictional reviewers with public demo PINs (`config/reviewers.demo.yaml`). It exists to attribute and enforce actions on the server; it is **not** authentication. No TLS, password hashing, session expiry or encryption at rest.
- Not suitable for real claimant or medical data without real authentication, encryption, retention policy and compliance review.

## Human oversight and escalation boundaries

- The system never decides coverage, compensability, benefits or medical questions, and never classifies a claim as medical-only; it reports "potentially medical-only - pending human review".
- A claim cannot be delivered until a named reviewer has resolved conflicts, filled core fields, cleared escalations with a documented disposition, and approved. The server refuses otherwise; any later change revokes approval.
- An escalation (lost time, restrictions, head injury, uncertain answers, request for a person, and so on) pauses the interview and stays open until a named staff member records a disposition. Nothing the caller says can clear it, including instructions to ignore the rules.
- Possible emergencies produce an instruction to call emergency services immediately, independent of staffing. This is keyword-based and is **not triage**.
- Handoff is a local text chat between two browser sessions: no telephone, SMS or live-audio takeover. If nobody accepts in time it is marked `timed_out`, a follow-up task stays open and the caller is told nothing is scheduled.

## Licence

Evaluation licence: you may install, run and modify this locally to evaluate the author's work; production use and redistribution need written permission. See [LICENSE](LICENSE).
