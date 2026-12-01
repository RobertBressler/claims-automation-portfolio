# Architecture

## Layers

1. **Source facts.** Every input file is registered by SHA-256 (`source_file`) and every
   row is kept verbatim (`source_record`). Re-ingesting an identical file is a no-op,
   and every derived fact points back to the exact row that produced it.
2. **Derived facts.**
   * `regulatory_event`: one per licence launch. `dedupe_key` excludes dates, so a
     corrected re-publication updates the event instead of duplicating it.
   * `coverage_fact`: one per policy or exemption. A later cancellation filing updates
     the same fact.
3. **Identity.** `canonical_business` and its append-only `canonical_alias` keys.
   Conflicts go to `identity_review`.
4. **Work.** `work_item` (one NEW item per business, ever), `cohort` and `cohort_entry`
   (frozen per weekday), and `contact_attempt` (one INITIAL per business, ever).
5. **Integration.** `crm_outbox`, written in the same transaction as the change it
   reports.
6. **Operations.** `pipeline_run`: one running job per kind; every run leaves stats or
   an error.

## Daily flow

```mermaid
sequenceDiagram
    participant S as n8n
    participant A as API
    participant D as Database
    participant H as Verification desk
    participant C as CRM
    S->>A: 05:45 POST /internal/ingest
    A->>D: new files only → adapters → identity → events / coverage facts
    S->>A: 06:30 POST /internal/cohort
    A->>D: expire stale items → score → freeze today's queue
    H->>D: claim initial contact (one INSERT; loser sees the winner)
    D-->>H: phone number released only to the winner
    H->>D: record outcome (DO_NOT_CONTACT suppresses permanently)
    S->>A: */5 POST /internal/outbox
    A->>C: deliver pending messages (idempotency key, backoff, dead letter)
```

## Identity resolution

| Key | Strength | Can attach alone? |
|---|---|---|
| Licence (jurisdiction + type + number) | Strong | Yes |
| Registry (entity) id | Strong | Yes |
| FEIN | Strong | Yes |
| Phone (E.164) | Weak | Yes |
| Address + ZIP | Weak | Yes |
| Legal name + town | Weak | Only with another key, or with DBA + town |
| DBA + town | Weak | Only with another key, or with name + town |

If the keys on one record point to **more than one** business, nothing is merged. The
record is held, every business involved moves to `REVIEW_HOLD` (out of every queue),
and `coverage_desk reviews` shows the decision to a human. Resolving it attaches the
held events and releases holds that no other open review still needs.

Coverage filings never create businesses. A filing that arrives before its licence is
re-linked automatically on the next ingest.

## Cohort selection

For each business with a licence event:

```
status ACTIVE?                    else  status_<status>
work item WORKED/EXPIRED?         then  work_item_<status>       (never again)
event inside its jurisdiction's eligibility window (or open item not yet expired)?
phone on file?                    else  no_phone_reachability_gate
business or phone suppressed?     then  suppressed_do_not_contact
coverage status as of today       COVERED → coverage_in_force
NO_RECORD and younger than grace  →     within_filing_grace
→ explainable score
```

Candidates are ranked by score, then freshness, then id (fully deterministic). The top
`target` (15) are frozen into today's cohort. Unworked items from earlier days compete
again as the **same** work item until their window closes. A short day stays short.

## Why SQLite

The guarantees need partial unique indexes, CHECK constraints, triggers and real
transactions, which SQLite (3.35+) has. It ships with Python, so the project has zero
runtime dependencies and the demo runs anywhere in seconds. `BEGIN IMMEDIATE` takes the
write lock up front, so concurrent writers queue instead of failing halfway. Moving to
PostgreSQL is a schema port, not a redesign: the same constraints are expressible there.
