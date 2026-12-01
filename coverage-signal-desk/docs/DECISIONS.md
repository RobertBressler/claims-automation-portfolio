# Decisions

Short records of the choices that shape the system, and what each one costs.

### D1. Business rules are database constraints
*Decision:* every guarantee (one initial contact, ratchet, no fabricated dates, frozen
cohorts, hard max) is a constraint, index or trigger.
*Why:* orchestration replays, double clicks and future code paths can't bypass a
constraint. *Cost:* some logic is written twice (SQL plus a friendly error in Python),
and the tests exercise both.

### D2. Never auto-merge a conflicting identity
*Decision:* a record whose keys name two businesses goes to human review, and both
businesses are held.
*Why:* a wrong merge spends one business's single initial contact on a different
company, and it can't be undone. *Cost:* a held business can miss a day.

### D3. No fabricated official dates
*Decision:* sources without issue dates produce `DIFF_DETECTED` events with a
`first_seen_date` only. The CHECK constraint forbids anything else.
*Why:* "first appeared in the regulator's file last week" is true; "licensed last week"
might not be. Scores and sheets say which one they mean.

### D4. Frozen, never-padded daily queues
*Decision:* a weekday's cohort is built once and frozen. A short day stays short.
*Why:* a stable list is auditable ("what did we know at 06:30?"), and padding with
weaker leads trains people to ignore the list. *Cost:* late data waits until tomorrow.

### D5. Filing grace before calling a new licence uninsured
*Decision:* `NO_RECORD` is not actionable until the licence is 10 days old.
*Why:* proof-of-coverage filings lag binding. Calling a three-day-old business about a
"gap" is usually wrong, and it is a bad first impression.

### D6. Transactional outbox to the CRM
*Decision:* CRM updates are written in the same transaction as the change, then
delivered asynchronously with idempotency keys.
*Why:* the CRM can be down without blocking a call or losing an outcome. *Cost:*
the CRM is eventually consistent, by minutes.

### D7. Standard library only at runtime
*Decision:* no runtime dependencies. pytest is pinned for tests.
*Why:* a smaller supply-chain surface and nothing to patch. *Cost:* a little more code
(HTTP handler, CSV) than a framework would need.

### D8. Synthetic data, generated deterministically
*Decision:* all data comes from a seeded generator, and tests fail if regeneration
differs or if a non-fictional phone number or email appears.
*Why:* the repository is public. Privacy is enforced by tests, not by good intentions.
