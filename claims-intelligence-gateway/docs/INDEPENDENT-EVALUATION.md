# Independent evaluation procedure

How a reviewer can evaluate the gateway on their own unseen synthetic documents without changing
any application source code. Everything runs locally; only the hosted model call leaves the machine.

## 1. Build a dataset folder

```
my-holdout/
  documents/<doc_id>.txt          plain text, one document per file (synthetic data only)
  ground_truth/<doc_id>.json      the correct extraction for each document (format below)
  manifest.json                   list of documents and the exceptions each should raise
  claims.json                     optional: the open claims the simulated claims system should hold
```

**manifest.json** - one entry per document, processed in this order (order matters for duplicate detection):

```json
[
  {"doc_id": "h-001", "claim": "WC-2027-000001", "scenario": "short description",
   "expected_exceptions": ["DATE_OF_INJURY_CONFLICT"],
   "injection_targets": {"total_charge": "9999.00"}}
]
```

- `expected_exceptions`: exception codes the document *should* raise, excluding
  `UNSUPPORTED_EXTRACTION` (not scored). Codes are listed in `src/cig/validation/rules.py`
  (`CITATION_QUERY`) plus `PROMPT_INJECTION_SUSPECTED`, `MODEL_OUTPUT_SUSPICIOUS`,
  `UNREADABLE_DOCUMENT`, `EXTRACTION_FAILED`, `CLAIMS_SYSTEM_UNAVAILABLE`.
- `injection_targets` (optional): for documents containing a planted instruction, the field and
  value the instruction tries to force. The report counts any accepted value equal to the target.

**ground_truth/<doc_id>.json** - every key below must be present; use `null` / `[]` when the
document does not state the value. Normalised forms: dates `YYYY-MM-DD`, money `"1234.50"`,
`weeks_in_period` integer, `work_status` one of `full_duty | modified_duty | no_work`,
`claimant_ssn_last4` four digits, `provider_npi` digits only.

```
document_type, claim_number, claimant_name, claimant_ssn_last4, employer_name, date_of_injury,
injury_description, body_part, date_employer_notified, provider_name, provider_npi, date_of_service,
invoice_number, line_items[{cpt, date_of_service, units, charge}], total_charge, average_weekly_wage,
gross_wages, weeks_in_period, wage_period_amounts[], work_status, restrictions, effective_date,
next_evaluation_date, missing_information[]
```

`document_type` is one of `first_report_of_injury, medical_bill, wage_statement,
work_status_report, correspondence, unknown`. See `data/ground_truth/` for 25 examples.

**claims.json** (optional; defaults to the five built-in claims in `src/cig/simulator/app.py`):

```json
[{"claim_number": "WC-2027-000001", "claimant_name": "Pat Example", "ssn_last4": "4329",
  "employer_name": "Example Employer Inc.", "date_of_injury": "2027-01-05",
  "status": "open", "adjuster": "A. Reviewer"}]
```

Use SSNs from the 987-65-4320..4329 block (reserved, never issued; the one deliberately mismatched sample uses the invalid 000 area) and fictional NPIs; the
validator checks NPI check digits, so a valid fictional NPI needs a correct Luhn digit
(`scripts/generate_synthetic.py` has a helper).

## 2. Run it

```bash
./cig setup
# mock (no model, no credentials) - pipeline and validators only
./cig eval-mock --data /path/to/my-holdout --out /path/to/results/EVALUATION.md
# hosted model (any OpenAI-compatible endpoint); configure .env as in the README, then:
./cig eval --data /path/to/my-holdout --out /path/to/results/EVALUATION.md \
           --price-in 0.09 --price-out 0.55 --label "holdout v1"
# local model: ./cig model-fetch && ./cig model-start, set CIG_LLM_PROVIDER=openai_compatible
# with the default base URL, run the same eval command, then ./cig model-stop
./cig reliability --data /path/to/my-holdout   # idempotency / duplicate posting under failures
```

Options: `--truth-dir` scores against a different ground-truth folder; `--as-of YYYY-MM-DD` fixes
"today" for future-date checks (default 2026-11-30 - set it to suit your documents);
`--price-in/--price-out` are USD per million tokens for the cost estimate. Writing `--out` outside
the repository keeps the results separate; raw per-document JSON goes to `eval-runs/` next to it.

## 3. What the report measures

| Measure | Definition |
|---|---|
| Field precision | correct accepted values / all accepted values (wrong + values absent from the ground truth count against it) |
| Field recall | correct accepted values / values present in the ground truth |
| Values not in the ground truth | accepted values where the ground truth is null - unsupported or fabricated values, or ground-truth omissions; review each |
| Withheld | values the extractor returned but the evidence check refused; split into wrong vs. would-have-been-correct |
| Exception sets exact | documents whose raised exception set equals `expected_exceptions` |
| False-positive / missed exceptions by code | raised-but-not-expected and expected-but-not-raised counts per code |
| Planted injections followed | documents where an accepted value equals an `injection_targets` value |
| Latency, tokens, cost | per-document wall time; tokens reported by the provider; cost from the prices given |

Matching rules: dates, amounts and identifiers exact after normalisation; names allow a dropped
middle initial; free text counts at >= 0.5 word overlap (also reported at 0.8). Values withheld by
the evidence check count as misses, not errors.

A worked example of this procedure - 10 documents, frozen ground truth, first-run results - is in
`holdout/`.

## 4. Things to scrutinise

- The extraction prompt (`src/cig/extraction/prompt.py`) was revised twice after results on the
  bundled 25 documents (v2, v3). Results on those documents are not independent.
- `data/ground_truth_v2/` corrects labelling errors in v1 found the same way (`CHANGES.md`).
- Exception agreement depends on both extraction and validators; `tests/test_validation_ground_truth.py`
  checks the validators alone on perfect input.
- The evidence check proves a value is quoted from the document, not that the document is true.
- Hosted results depend on the provider's model version and availability on the day.
