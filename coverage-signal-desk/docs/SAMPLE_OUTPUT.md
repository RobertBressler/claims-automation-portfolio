# Sample output

Verbatim output of `python -m coverage_desk demo` on the committed synthetic data set (cohort date 2026-11-30). Regenerate with `make demo`.

```text
== ingest: 7 files, identity {'created': 34, 'matched': 1, 'held': 1}, coverage {'matched': 18, 'unmatched': 8}
   northbridge/licenses_2026-11-27.csv: 42 rows, 26 kept, rejected {'lane_not_configured': 1, 'not_a_business': 6, 'renewal_not_first_term': 6, 'status_not_active': 3}
   eastmere/snapshot_2026-11-09.csv (baseline): 12 rows, 0 kept, rejected {'baseline_existing_licence': 12}
   eastmere/snapshot_2026-11-16.csv: 17 rows, 5 kept, rejected {'already_in_earlier_snapshot': 12}
   eastmere/snapshot_2026-11-23.csv: 22 rows, 5 kept, rejected {'already_in_earlier_snapshot': 17}
   coverage/policies_2026-11-27.csv: 22 rows, 22 kept, rejected {}
   coverage/policies_2026-11-28_cancellations.csv: 1 rows, 1 kept, rejected {}
   coverage/exemptions_2026-11-27.csv: 3 rows, 3 kept, rejected {}

== cohort 2026-11-30: 13 businesses; excluded {'coverage_in_force': 9, 'no_phone_reachability_gate': 1, 'outside_eligibility_window': 1, 'status_review_hold': 2, 'suppressed_do_not_contact': 1, 'within_filing_grace': 7}

# Coverage verification queue - Monday 30 November 2026

13 of 15 slots filled. _13 of 15: not padded - only qualified businesses are listed_

| # | Business | City | Coverage | Score | Why this business, today | Phone |
|---|---|---|---|---|---|---|
| 1 | Bluewater Roofing LLC | Easton Bay | LAPSED | 75 | +40 coverage lapsed recently with no replacement on file; +25 high hazard trade: class 5551 Roofing; +10 licensed 25 day(s) ago | ***-***-0140 |
| 2 | Harbor Electric Group Inc | Pine Hollow | LAPSED | 70 | +40 coverage lapsed recently with no replacement on file; +15 medium hazard trade: class 5190 Electrical work; +15 licensed 11 day(s) ago | ***-***-0156 |
| 3 | Sable Electric Services LLC | Easton Bay | LAPSED | 70 | +40 coverage lapsed recently with no replacement on file; +15 medium hazard trade: class 5190 Electrical work; +15 licensed 12 day(s) ago | ***-***-0109 |
| 4 | Copper Plumbing & Mechanical LLC | Harlow | NO_RECORD | 70 | +35 no workers' compensation policy or exemption on file; +15 medium hazard trade: class 5537 Heating and air conditioning; +15 licensed 13 day(s) ago; +5 2 new credentials - growing operation | ***-***-0147 |
| 5 | Stonegate Roofing Co | Pine Hollow | NO_RECORD | 70 | +35 no workers' compensation policy or exemption on file; +25 high hazard trade: class 5551 Roofing; +10 licensed 27 day(s) ago | ***-***-0179 |
| 6 | Larkspur Pinecrest Carpentry Services LLC | Ashby Point | NO_RECORD | 68 | +35 no workers' compensation policy or exemption on file; +25 high hazard trade: class 5645 Residential carpentry; +8 new in the regulator's file (source publishes no issue date) | ***-***-0100 |
| 7 | Bramble Electric Co | Pine Hollow | NO_RECORD | 65 | +35 no workers' compensation policy or exemption on file; +15 medium hazard trade: class 5190 Electrical work; +15 licensed 13 day(s) ago | ***-***-0173 |
| 8 | Silverline Air & Heat Co | Easton Bay | LAPSED | 65 | +40 coverage lapsed recently with no replacement on file; +15 medium hazard trade: class 5537 Heating and air conditioning; +10 licensed 18 day(s) ago | ***-***-0112 |
| 9 | Cobalt Air & Heat Co | Marrow Creek | NO_RECORD | 60 | +35 no workers' compensation policy or exemption on file; +15 medium hazard trade: class 5537 Heating and air conditioning; +10 licensed 20 day(s) ago | ***-***-0129 |
| 10 | Copper Pinecrest Plumbing Services LLC | Wren Harbor | NO_RECORD | 58 | +35 no workers' compensation policy or exemption on file; +15 medium hazard trade: class 5183 Plumbing; +8 new in the regulator's file (source publishes no issue date) | ***-***-0199 |
| 11 | Vale Roofing Services LLC | Pine Hollow | EXEMPT_OFFICERS_ONLY | 50 | +15 officer exemption only - employees would be uncovered; +25 high hazard trade: class 5551 Roofing; +10 licensed 26 day(s) ago | ***-***-0132 |
| 12 | Alder Air & Heat Services LLC | Pine Hollow | EXEMPT_OFFICERS_ONLY | 40 | +15 officer exemption only - employees would be uncovered; +15 medium hazard trade: class 5537 Heating and air conditioning; +10 licensed 19 day(s) ago | ***-***-0164 |
| 13 | Norcross Umber Comfort Systems LLC | Corvale | EXEMPT_OFFICERS_ONLY | 38 | +15 officer exemption only - employees would be uncovered; +15 medium hazard trade: class 5537 Heating and air conditioning; +8 new in the regulator's file (source publishes no issue date) | ***-***-0123 |

Openers by coverage status:

- **LAPSED**: Verification call: confirm whether coverage was replaced after the lapse on file.
- **NO_RECORD**: Verification call: confirm whether the business has employees and coverage in force.
- **EXEMPT_OFFICERS_ONLY**: Verification call: the exemption covers named officers only - ask about employees and subcontracted labour.

== claimed initial contact #1 for Bluewater Roofing LLC (desk-1)
== second claim refused as designed: business 12 already had its initial contact (attempt #1 by desk-1 at 2026-11-30T16:38:07+00:00)
== outbox delivered: {'sent': 2, 'retry': 0, 'dead': 0}
== identity reviews waiting for a human: 1
```
