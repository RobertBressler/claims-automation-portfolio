# Coverage Signal Desk

Developed by Robert Bressler, an insurance professional with 16 years of workers’ compensation claims experience and a technical focus on software development, systems integration, and intelligent workflow automation.

**Newly licensed contractors in; a verified, explainable, do-not-contact-safe workers' compensation coverage-verification queue out, every weekday morning.**

This is a portfolio demonstration. It runs only on synthetic data (fictional jurisdictions, businesses, carriers and phone numbers). It is not a commercial product and has no production deployment.

## The insurance problem

On a workers' comp claim, one of the first questions an adjuster answers is *was there coverage in force on the date of injury?* When the answer is no, the claim doesn't disappear. In many states it moves up the contracting chain to the general contractor as statutory employer. It also shows up at premium audit, as uninsured subcontractor payroll the policyholder never expected to pay for.

Most of those gaps are visible weeks before the injury. A contractor gets a state licence, starts hiring, and either never binds a policy, lets one cancel for non-payment, or works under an officer exemption that covers nobody on the payroll. The signals are in licensing publications and coverage filings that don't share identifiers and publish dates differently.

## The technical solution

Coverage Signal Desk asks the coverage question **prospectively, every morning, for every newly licensed contractor**:

1. **Ingests** state licensing publications and workers' comp proof-of-coverage and exemption filings (structured CSV; one adapter per source).
2. **Resolves identity** deterministically. One real business is one record, no matter how many licences, phone numbers or filings describe it. Ambiguous matches go to a human review queue.
3. **Determines coverage status** as of today with explicit business rules: `COVERED`, `LAPSED`, `EXEMPT_OFFICERS_ONLY` or `NO_RECORD`. A filing-lag grace period means a business licensed three days ago isn't flagged before its policy could reasonably appear.
4. **Scores and explains** each gap: severity, class-code hazard tier, how fresh the event is, and growth signals. Every point in the score is listed in plain words.
5. **Builds a frozen daily queue** of at most 15 businesses, never padded, for whoever makes the verification calls (a carrier compliance or premium-audit unit, or an agency new-venture desk).
6. **Guarantees each business gets one initial contact**, and syncs every outcome to a CRM through a transactional outbox. Scheduled n8n workflows call the service's internal API.

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Sources (synthetic)"]
        NB["Northbridge licences<br/>ORIGINAL_DATE"]
        EM["Eastmere snapshots<br/>DIFF_DETECTED"]
        WC["WC policies +<br/>officer exemptions"]
        DNC["Do-not-contact list"]
    end
    N8N["n8n schedules<br/>05:45 ingest · 06:30 cohort · */5 outbox"] -->|bearer token| API["Internal API"]
    API --> ING["Adapters → identity resolution"]
    Sources --> ING
    ING --> DB[("SQLite<br/>constraints · triggers · ledger")]
    DB --> COV["Coverage status<br/>as of today"]
    COV --> SC["Explainable score"]
    SC --> COH["Frozen weekday cohort<br/>15 target · 20 hard max"]
    COH --> DESK["Verification desk<br/>claim → call → outcome"]
    DESK --> DB
    DB --> OUT["Transactional outbox"] --> CRM["CRM (system of record)"]
    ING -.conflict.-> REV["Identity review<br/>(human decides)"]
```

## Data flow

```mermaid
flowchart TD
    A["Source files<br/>(SHA-256 registered, rows kept verbatim)"] --> B["Adapters: parse, filter,<br/>report why rows were rejected"]
    B --> C["Identity resolution<br/>strong keys / weak hints"]
    C -->|one match| D["Licence events +<br/>coverage facts"]
    C -->|conflict| R["identity_review<br/>businesses held out of queues"]
    D --> E["Eligibility gates<br/>status · window · phone · suppression"]
    E --> F["Coverage status as of date<br/>+ filing grace"]
    F -->|covered or in grace| X["Excluded, counted by reason"]
    F -->|gap| G["Score with itemised reasons"]
    G --> H["Frozen cohort (ranked, target 15)"]
    H --> I["Claim: one INSERT releases the phone,<br/>loser sees the winner"]
    I --> J["Outcome recorded;<br/>DO_NOT_CONTACT suppresses permanently"]
    J --> K["Outbox row (same transaction)<br/>→ CRM with idempotency key"]
```

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/DOMAIN.md](docs/DOMAIN.md), [docs/DECISIONS.md](docs/DECISIONS.md).

## Technology stack and key engineering decisions

- **Python 3.10+, standard library only at runtime** (HTTP server, CSV, `sqlite3`). pytest is the only dependency, for tests.
- **SQLite 3.35+** with partial unique indexes, CHECK constraints, triggers and `BEGIN IMMEDIATE` transactions. Porting to PostgreSQL would be a schema port, not a redesign.
- **n8n** workflow definitions for scheduling ([orchestration/n8n](orchestration/n8n)); all logic stays in the service.
- **GitHub Actions** CI workflow: tests on Python 3.10 and 3.12, the demo, and a secret scan.

Business rules are enforced by the database, not just by application code. Code that forgets a check is a bug; a constraint that gets forgotten is a failed INSERT.

| Guarantee | Enforced by |
|---|---|
| One initial contact per business, ever, even with eight people clicking at once | partial unique index `contact_attempt_one_initial` and a claim-and-consume trigger, in one statement |
| A contacted or do-not-contact business can never look new again | `canonical_status_ratchet` trigger |
| No fabricated official dates: a source without issue dates can only say "first appeared" | `regulatory_event_date_ck` CHECK constraint |
| A record matching two businesses is never auto-merged | identity rules plus the `identity_review` queue, with both businesses held out of every cohort |
| A day's queue can't change after it's built, and never exceeds 20 | `cohort_entry_frozen`, `cohort_never_unfreezes`, `cohort_entry_hard_max` triggers |
| One work item per business; unworked items carry forward and don't duplicate | partial unique index `work_item_one_new` |
| A CRM outage never loses an update | transactional outbox with idempotency keys, exponential backoff and a dead-letter state |
| Replaying any scheduled job is harmless | content-addressed ingest (SHA-256), frozen cohorts, a one-running-job-per-kind index |

Domain logic ([docs/DOMAIN.md](docs/DOMAIN.md)):

- Coverage in force is end-exclusive and cancellation-aware. A policy cancelled *on* the as-of date is not coverage.
- Officer exemptions are coverage for named officers, not employees.
- Lapses are separated from never-insured, and old expirations are not counted as recent lapses.
- Trades map to illustrative NCCI-style class codes and hazard tiers in one config file ([config/lanes.json](config/lanes.json)).
- Source traps handled and tested: renewals that don't advance the effective date, exact status matching ("NOT ACTIVE" is not active), snapshot diffing for sources with no dates, lossless mojibake repair, late cancellation filings that correct an earlier record.
- Identity resolution distinguishes strong keys (licence, registry ID, FEIN) from weak hints (phone, address, name plus town). Aliases are append-only.

## Installation and configuration

Requires Python 3.10+ and SQLite 3.35+ (bundled with current Python). No runtime dependencies.

```bash
git clone <this repository> && cd <repository folder>/coverage-signal-desk
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt       # pytest only
```

Configuration:

- `config/lanes.json`: jurisdictions, trade-to-class-code map, eligibility windows, grace and lapse days, score weights. Override with `--config PATH`.
- `COVERAGE_DESK_API_TOKEN`: required only for `serve`; at least 32 characters. The server refuses to start without it.
- `--db` selects the SQLite file (`desk.sqlite3`, git-ignored). `--crm` selects the CRM stand-in file (`crm.jsonl`, a JSON-lines file in this demo).

## Five-minute demonstration

Run from the `coverage-signal-desk/` folder.

1. **One command (about 1 minute).** `python -m coverage_desk demo` ingests the synthetic files, builds the 2026-11-30 queue, claims one contact, shows a second claim refused, and delivers the outbox. It uses a temporary directory.
2. **Step through it (about 3 minutes).** The same pipeline, one command at a time:

```bash
python -m coverage_desk ingest   --db desk.sqlite3          # per-source kept/rejected counts
python -m coverage_desk cohort   --db desk.sqlite3 --date 2026-11-30   # queue size, exclusions by reason
python -m coverage_desk sheet    --db desk.sqlite3 --date 2026-11-30 --format csv   # explained scores, phones masked
python -m coverage_desk claim    --db desk.sqlite3 --business 12 --work-item 1 --date 2026-11-30 --by desk-1   # releases the phone
python -m coverage_desk claim    --db desk.sqlite3 --business 12 --work-item 1 --date 2026-11-30 --by desk-2   # refused (exit 2)
python -m coverage_desk complete --db desk.sqlite3 --attempt 1 --outcome QUOTE_REQUESTED
python -m coverage_desk reviews  --db desk.sqlite3          # identity conflict waiting for a human
```

3. **Show the guarantees (about 1 minute).** `python -m pytest -q tests/test_ledger.py tests/test_schema_guarantees.py` runs the 8-thread claim race and the direct database attacks.

Optional: `COVERAGE_DESK_API_TOKEN=<32+ characters> python -m coverage_desk serve --db desk.sqlite3 --crm crm.jsonl` starts the local API that the n8n workflows call. Delete `desk.sqlite3` to start over.

## Representative output

Captured from `python -m coverage_desk demo`; full run in [docs/SAMPLE_OUTPUT.md](docs/SAMPLE_OUTPUT.md).

```text
== ingest: 7 files, identity {'created': 34, 'matched': 1, 'held': 1}, coverage {'matched': 18, 'unmatched': 8}
== cohort 2026-11-30: 13 businesses; excluded {'coverage_in_force': 9, 'no_phone_reachability_gate': 1,
   'outside_eligibility_window': 1, 'status_review_hold': 2, 'suppressed_do_not_contact': 1, 'within_filing_grace': 7}

| # | Business                         | Coverage  | Score | Why this business, today                                        |
|---|----------------------------------|-----------|-------|-----------------------------------------------------------------|
| 1 | Bluewater Roofing LLC            | LAPSED    | 75    | +40 coverage lapsed recently with no replacement on file;       |
|   |                                  |           |       | +25 high hazard trade: class 5551 Roofing; +10 licensed 25d ago |
| 4 | Copper Plumbing & Mechanical LLC | NO_RECORD | 70    | +35 no policy or exemption on file; +15 class 5537 HVAC;        |
|   |                                  |           |       | +15 licensed 13d ago; +5 2 new credentials                      |

== claimed initial contact #1 for Bluewater Roofing LLC (desk-1)
== second claim refused as designed: business 12 already had its initial contact (attempt #1 by desk-1)
== outbox delivered: {'sent': 2, 'retry': 0, 'dead': 0}
== identity reviews waiting for a human: 1
```

The table is an abridged, reformatted view of the real sheet (two of 13 rows, reasons shortened, claim timestamp omitted). Exact rows and wording are in [docs/SAMPLE_OUTPUT.md](docs/SAMPLE_OUTPUT.md).

## Automated testing

```bash
pip install -r requirements-dev.txt
python -m pytest -q          # 92 tests, roughly 15 to 20 s (make test runs the same command)
```

The CI workflow runs the suite on Python 3.10 and 3.12, then the demo. What each test file proves is in [docs/TESTING.md](docs/TESTING.md). Highlights:

- Schema guarantees are tested by attacking the database directly.
- An 8-thread race proves exactly one claim wins and every loser is shown the same winner.
- Coverage edge cases, adapter traps, cohort freezing, carry-forward and expiry, outbox retry and dead-letter.
- API authentication, plus guard tests that fail if any non-synthetic phone number or email enters the data set.

## Known limitations

- Synthetic data only. Jurisdictions, regulators, carriers and class-code assignments are fictional or illustrative. No real state data feed is connected; real feeds would need new adapters and a review of each source's terms of use.
- The CRM is a JSON-lines file stand-in. No real CRM integration was built or tested.
- The n8n workflow files are provided, but the tests exercise the HTTP API they call, not n8n itself.
- Score weights are illustrative and not validated against real outcomes. No claim is made about lead quality, conversion or savings.
- SQLite with a single writer: right for a demo or a small desk, not for multi-site scale.
- Class codes are a triage signal, not a rating; real classification needs underwriting review.
- Identity resolution uses exact normalised keys, with no fuzzy matching.

## Security and privacy considerations

Details in [docs/SECURITY.md](docs/SECURITY.md).

- All data is synthetic. Phone numbers use only the 555-01XX range reserved for fiction, and ZIP codes the unassigned 000xx range. Guard tests enforce this.
- The API refuses to start without a 32+ character token, compares tokens in constant time, binds to localhost, caps request bodies and returns no stack traces.
- Phone numbers are masked on every exported sheet. The full number is released only by a successful claim.
- Do-not-contact outcomes suppress the business and phone permanently; the database refuses to reverse them.
- No runtime dependencies; the test dependency is version-pinned and CI actions are SHA-pinned. The CI workflow scans the full git history for secrets.
- Source rows are stored verbatim for audit. A real deployment would put that store under normal PII access controls and retention policy.

## Human oversight and escalation boundaries

The system prioritises and records. People decide. It does **not**:

- decide whether a business is actually uninsured. It reports what the filings on record show, and the verification call confirms the facts;
- contact anyone. It produces a queue; a person places the call, and the first-contact rule limits outreach to one;
- resolve ambiguous identities. A record that matches two businesses is held, and both businesses stay out of every queue until a person decides;
- make coverage, claim, underwriting, rating or legal determinations, or assign a class code with any authority;
- override a do-not-contact request, or pad a short day with weaker leads.

Escalation paths in the system: the identity review queue (`reviews`), the dead-letter state for failed CRM deliveries, and the run ledger, which records every job's stats or error.

## Measured results

Only what was run: the 92-test suite passes, and the demo on the committed synthetic data set produces the output above (34 businesses created, 13 in the 2026-11-30 queue, 1 identity conflict held for review). No accuracy, throughput, time-saving or business-impact figures exist or are claimed.

## Repository map

```
coverage_desk/        the service (standard library only)
  schema.sql          every guarantee as a constraint, index or trigger
  adapters/           one parser per source; parse and filter, never write
  identity.py         deterministic canonical identity + review queue
  coverage.py         coverage status as of a date
  scoring.py          explainable score
  cohort.py           frozen weekday queue, carry-forward, expiry
  ledger.py           one-initial-contact ledger, outcomes, suppression
  outbox.py           transactional outbox to the CRM
  pipeline.py         ingest + run ledger
  api.py, cli.py      orchestrator endpoints and command line
config/lanes.json     jurisdictions, trades, class codes, windows, weights
data/synthetic/       deterministic synthetic data set + MANIFEST.json
scripts/              synthetic data generator
orchestration/n8n/    the three scheduled workflows
tests/                92 tests
docs/                 architecture, domain, decisions, security, testing, demo script
```

---

## About the author

I am an insurance professional with 16 years of experience in workers’ compensation claims, combining extensive industry knowledge with hands-on software development, systems integration, and workflow automation.

My claims experience provides a practical understanding of claims operations, information gathering, documentation, decision-making, exception handling, and the importance of human oversight in complex insurance workflows.

Alongside my insurance career, I independently design, build, deploy, and maintain software applications and automation systems. My technical experience includes:

- Python and FastAPI
- REST APIs, webhooks, and JSON
- PostgreSQL and database integration
- Linux system administration
- Docker and containerized applications
- Git and GitHub
- Workflow automation and API orchestration
- AI-assisted software development
- Large language model integration
- Voice-based AI and conversational workflows
- Automated testing, production monitoring, and disaster recovery

My particular interest is applying technology to real insurance problems: reducing repetitive administrative work, improving data quality, streamlining claims intake, identifying exceptions, and supporting informed human decision-making.

I bring an operational perspective to software development, with an emphasis on reliability, maintainability, data privacy, and practical business outcomes.

This portfolio demonstrates how insurance domain expertise and modern software engineering tools can work together to improve claims operations.

---

© 2026 Robert Bressler. Evaluation licence: you may install, run and modify this locally to evaluate the author's work; production use and redistribution need written permission. See [LICENSE](LICENSE).
