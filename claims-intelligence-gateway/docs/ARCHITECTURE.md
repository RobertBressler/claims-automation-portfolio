# Architecture

One Python process (FastAPI) serves the adjuster UI, runs a single extraction worker and an
outbox dispatcher, and mounts a separate fictional claims-system app at `/sim` that has its own
database. The gateway reaches the simulator over HTTP through the same guarded client it would
use for a real system.

## Components

```mermaid
flowchart TB
  subgraph app[Gateway process - FastAPI]
    UI[Adjuster UI<br/>Jinja templates] --> REV[review/service.py<br/>corrections, decisions]
    UI --> PIPE[pipeline.py]
    PIPE --> SEC[security/<br/>masking, injection scan, egress guard]
    PIPE --> EXT[extraction/<br/>prompt, parse, evidence check]
    EXT --> LLM[llm/ providers<br/>OpenAI-compatible, Claude, mock]
    PIPE --> VAL[validation/rules.py]
    VAL --> RET[retrieval/<br/>FTS5 manual + fee schedule]
    REV --> OBX[integration/outbox.py<br/>dispatcher thread]
    PIPE & REV & OBX --> DB[(SQLite<br/>+ HMAC audit chain)]
  end
  LLM -->|HTTPS allowlist| MODEL[Hosted or local model endpoint]
  OBX -->|HTTP + Idempotency-Key| SIM[Simulated claims system<br/>own database, failure injection]
  PIPE -->|claim lookup| SIM
```

## Data flow

```mermaid
flowchart LR
  subgraph intake[Intake]
    U[Upload / sample loader] --> M[Mask SSN and DOB]
    M --> RD{Readable?}
    RD -- no --> Q
    RD -- yes --> INJ[Injection scan]
  end
  INJ --> X[LLM extraction<br/>schema-constrained]
  X -->|parse / schema error| R[Repair once] --> X
  X --> EV[Evidence verification<br/>quote located, value readable]
  EV --> CL[Claim lookup<br/>claims system]
  CL --> V[Deterministic validators<br/>+ cited manual sections]
  V --> Q[(Review queue)]
  Q --> H{Adjuster}
  H -- correct --> V
  H -- reject / request info --> Q
  H -- accept --> OB[(Outbox<br/>idempotency key)]
  OB --> D[Dispatcher<br/>retry, backoff, dead letter]
  D -->|HTTPS allowlist| S[Claims system API<br/>simulated]
  subgraph audit[Every step]
    A[(Hash-chained audit log)]
  end
```

## Main flows

1. **Ingest** (`pipeline.Gateway.ingest`): store the original text locally, derive a masked copy
   (`security/redaction.py`), hash the normalised content for duplicate detection.
2. **Process** (`pipeline.Gateway.process`): unreadable or empty input stops here. Otherwise the
   masked text is scanned for instructions aimed at automation, sent to the provider inside a
   random-boundary wrapper, parsed and validated against `models.ModelExtraction`
   (`extraction/extractor.py`). A schema or JSON failure gets one repair attempt with the error
   message; a second failure produces an `EXTRACTION_FAILED` work item with no values.
3. **Verify** (`extraction/evidence.py`): each value's quote must be found in the masked text as
   a contiguous run of words and numbers, and the normalised value must be readable from that
   quote. Withheld values stay visible to the reviewer but are never pre-filled or posted.
4. **Validate** (`validation/rules.py`): the claim file is fetched from the claims system; the
   rules compare identifiers and dates, recompute totals and wages, check NPIs, apply the
   fictional fee schedule, and detect duplicates against earlier documents. Each issue is
   `blocking` or `warning` and gets a citation found by full-text retrieval.
5. **Review** (`review/service.py`): the only module that can create a posting. Corrections are
   normalised, re-validated and versioned; decisions require the version the reviewer saw,
   written reasons for overrides, and a supervisor for security flags. Some issues (unreadable,
   unknown claim, identity mismatch) cannot be overridden at all.
6. **Post** (`integration/outbox.py`): accepting writes one outbox row in the same transaction
   as the decision. The dispatcher delivers it with a fixed `Idempotency-Key`; the simulator
   returns the original receipt for a repeat, so retries after a lost response cannot create a
   second posting. Rows left mid-delivery by a crash are reclaimed after a lease expires.

## Design decisions

- **Values are copied, not interpreted, by the model.** Dates, amounts and identifiers are
  normalised by deterministic code, so the same text always gives the same value and the logic
  is unit-tested.
- **Evidence before value.** The schema puts `evidence` ahead of `value`, so a constrained
  decoder copies the quote first and then the value from it.
- **Fail closed.** No usable output means an empty work item for a person, never a guess.
- **One SQLite file, one lock.** The web threadpool, the extraction worker and the dispatcher
  share a connection behind a re-entrant lock (`db.DB`), which keeps a single-user demo simple
  and correct. A multi-user deployment would use PostgreSQL and a job queue.
- **One extraction at a time.** CPU inference is the bottleneck; a single worker keeps latency
  predictable and avoids contention with anything else on the machine.
- **Simulator in the same process, separate database.** Keeps the demo to one command while
  still exercising real HTTP, authentication headers, idempotency and failure handling.

## Data model (SQLite)

`documents` (original + masked text, hash, status) · `extractions` (provider, model, every
attempt with raw output, normalised result) · `work_items` (type, claim match, issues, status,
version) · `corrections` · `decisions` · `outbox` (unique per work item, idempotency key,
attempts, receipt) · `audit_log` (HMAC chain) · `reference_fts` (FTS5 index of the fictional
manual and fee schedule). The simulator keeps `claims`, `postings` and `faults` in its own file.
