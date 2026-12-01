# Claims Technology Portfolio

Developed by Robert Bressler, an insurance professional with 16 years of workers’ compensation claims experience and a technical focus on software development, systems integration, and intelligent workflow automation.

Three working demonstrations of software for workers' compensation claims and coverage operations. All three
run on synthetic data only; none is a commercial product or has a production deployment.

## For claims and operations leaders

Each project takes a familiar part of the claims process and shows how software can take the
repetitive work off the desk while leaving the decisions with licensed people:

| Project | The claims problem | What it does |
|---|---|---|
| **Coverage Signal Desk** | Coverage verification depends on spotting when an employer's licensing or coverage status changes. | Applies business rules to licensing data and produces a prioritised, explainable verification queue for staff. |
| **Claims Workflow Lab** | First notice of injury arrives by phone and form, often incomplete, and medical-only claims must be separated from lost-time claims that need escalation. | A structured intake workbench and a voice interviewer that ask the right questions, flag lost-time indicators, keep a person in control of every decision, and export clean structured data. |
| **Claims Intelligence Gateway** | Medical bills, wage statements and status reports have to be read, matched to the right claim, checked and keyed in. | An AI model reads the documents, every value is checked against the document, identifying details are checked against the claim file, and an adjuster reviews exceptions before anything reaches the claim system. |

What ties them together: the system prepares, checks and explains; the adjuster decides. None of
the projects makes compensability, reserve, treatment or payment decisions.

## For technical reviewers

| | Coverage Signal Desk | Claims Workflow Lab | Claims Intelligence Gateway |
|---|---|---|---|
| Core capability | Rules engine and structured data processing | Speech-to-text / text-to-speech intake, workflow state, human-in-the-loop | Evidence-grounded LLM extraction, exception management, defensive AI |
| Integration | REST API, CRM-style export, workflow orchestration | Simulated downstream systems, idempotent delivery, structured export | Transactional outbox with idempotency keys, retries, receipts, failure injection |
| AI | None (deterministic by design) | Local speech models (CPU) | Hosted or local LLM with JSON-schema output; mock mode without credentials |
| Measured results | Test suite and demo output | Test suite, browser check, CPU speech timings | Field precision/recall and exception agreement on 25 synthetic documents (hosted, local, mock), plus a 10-document unseen holdout check |
| Location | `coverage-signal-desk/` | `claims-workflow-lab/` | `claims-intelligence-gateway/` |

Each project's README, with the documents it links, covers architecture and data flow, installation, a
five-minute demonstration, tests, limitations and a 60-90 second demo script.

## How to look at them

Every project runs locally with one or two commands, or all three together with `docker compose up`,
and needs no accounts or API keys for its demonstration mode. Start with the installation section of any README (headed "Installation and configuration", "Install and configure" or "Run it"). Known limitations are listed in
each project rather than hidden, including evaluation caveats (small, self-authored synthetic
data sets).
