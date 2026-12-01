# Testing

```bash
pip install -r requirements-dev.txt
python -m pytest -q          # 92 tests, roughly 15-20 s; the CI workflow runs Python 3.10 and 3.12
```

| File | What it proves |
|---|---|
| `test_schema_guarantees.py` | The database itself refuses forbidden states: the ratchet, append-only aliases, one alias per business, no fabricated dates (4 variants), cohort hard max, frozen-cohort immutability, one work item and one initial contact per business, outcome-once, one running job per kind, transaction rollback. |
| `test_adapters.py` | Licensing source traps: first-term rule against unadvanced renewals, exact status matching (`NOT ACTIVE` is not active), individuals, applicants and unconfigured lanes never callable, unparseable dates counted rather than guessed. |
| `test_identity.py` | Strong keys survive phone changes (and keep the old phone), phone alone attaches, name alone never merges, name plus DBA confirm, conflicting records are held and resolved by a human, coverage never creates businesses. |
| `test_coverage.py` | In force, cancellation before and *on* the as-of date, future-dated policies, old expiry vs recent lapse, officer exemptions, revoked exemptions, policy precedence. |
| `test_scoring.py` | The score equals the sum of its explained parts; unknown dates are never shown as an age. |
| `test_cohort.py` | Every exclusion is counted; frozen rebuilds; preview writes nothing; weekends refused; cap and overflow; carry-forward as the same work item; worked businesses never return; expiry; filing grace. |
| `test_ledger.py` | Claim releases the number and consumes the business; the loser is shown the winner; **8 concurrent claimers → exactly one winner**; claims outside the cohort or on suppressed numbers are refused; DNC is permanent; outcomes validated and recorded once. |
| `test_outbox.py` | Idempotent enqueue, delivery, exponential backoff, dead-letter after max attempts, CRM-side de-duplication. |
| `test_pipeline.py` | Identical re-ingest changes nothing, the snapshot baseline produces no events, mojibake repair, a late cancellation turns COVERED into LAPSED, coverage filed before the licence is re-linked, the run ledger records success and failure, overlap is blocked, stale locks expire. |
| `test_api.py` | Missing, wrong and near-miss tokens rejected; health leaks nothing; a full orchestrated day including replay; clean 4xx on bad input and oversize bodies; refusal to start with a weak token. |
| `test_synthetic_data.py` | The committed data set stays synthetic, and the generator is deterministic byte for byte. |
| `test_cli.py` | The end-to-end demo runs; exported sheets mask phone numbers; completing an attempt twice is a clean refusal. |

The concurrency test opens eight independent connections that start simultaneously
behind a barrier. It was run repeatedly during development without a failure.
