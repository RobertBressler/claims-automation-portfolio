# Proposed repository description and resume bullet

Both are limited to behaviour that is implemented and tested in this repository.

**GitHub description (under 350 characters)**

> Synthetic workers' comp intake demo: maps two simulated carrier JSON formats into one auditable claim model, enforces
> reviewer approval server-side, delivers once to a mock claims API (retries + idempotency), and runs a local
> speech-to-text / text-to-speech interview that pauses for human handoff on versioned escalation rules. Python, FastAPI, SQLite.

**Topics:** `insurtech` `workers-compensation` `fastapi` `pydantic` `sqlite` `speech-to-text` `human-in-the-loop` `idempotency`

**Resume bullet**

> Built a two-workflow claims intake demo (Python, FastAPI, Pydantic, SQLite) on synthetic data: an exception workbench that
> preserves source evidence, distinguishes unknown from false, and delivers reviewer-approved records exactly once to a
> simulated claims API through timeouts and restarts; and a local voice interviewer (faster-whisper, Kokoro) whose versioned
> escalation rules pause automation for a human text handoff. Covered by 221 automated tests, 12 audio scenarios and 25 browser checks.

**Shorter variant**

> Designed and tested a synthetic workers' comp intake system with auditable multi-source data mapping, server-enforced
> human approval, idempotent downstream delivery, and a rules-driven voice interview with human handoff.

Do not describe this project as production-ready, clinically reviewed, carrier-integrated, or as performing telephone
transfers; none of those is true.
