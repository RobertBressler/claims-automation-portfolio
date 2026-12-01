# Known limitations

This is a demonstration built to show design judgement, not a production claims system.

**Data and evaluation**
- 25 synthetic text documents written from templates by the same person who wrote the ground
  truth, prompt and validators; no scanned images or PDFs, no OCR.
- Numbers in `EVALUATION.md` describe this set only. Mock-mode numbers say nothing about a model.
- The only held-out data is a 10-document check (`holdout/README.md`), run once. It showed the
  limits listed there: an instruction written in ordinary business language was not flagged by
  the pattern-based injection detector (it was not followed), a placeholder was accepted as an
  invoice number, and clinical shorthand such as "RTW LD" is not understood by the work-status
  normaliser. These have deliberately not been fixed against that set.

**Domain simplifications**
- Forms are simplified: no IAIABC EDI (FROI/SROI), no full CMS-1500/UB-04 fields (ICD-10
  diagnosis, place of service, modifiers, rendering vs billing provider, TIN), and a shortened
  first report (no FEIN, policy number, date last worked, witnesses).
- The FROI samples show a carrier claim number, as after first notice of loss; matching a
  report to a claim by name, date of injury and employer when no number exists is not built.
- Duplicate detection covers identical documents and the same provider + invoice number; it
  does not yet catch the same service billed under a different invoice number.
- Average weekly wage uses a fictional 13-week convention; real jurisdictions differ. The fee
  schedule and manual are invented; no bill-review reductions or explanations of review.
- Work status is reduced to full duty / modified duty / no work; no MMI, return-to-work dates
  or status-change checks.

**Model and extraction**
- Evidence verification proves a value appears in a properly quoted line, not that the
  document is truthful.
- The published results use a hosted model (Qwen3-235B on DeepInfra): documents are sent to a
  third-party API (synthetic data only here), results depend on the provider's model version and
  availability, and each document took tens of seconds. A real deployment would need a data
  processing agreement, retention terms and a fallback provider.
- The local option (a 7B model on CPU) is free but slow (30-60 s per document) and less accurate;
  its runs are kept in EVALUATION.md for comparison.
- The Anthropic provider is tested against the official SDK (2.15) with a stubbed transport -
  request shape, structured-output format, refusal handling, egress guard - but has not been
  run against the live API from this repository (that needs a key and sends documents off the
  machine).
- Transport errors from the model are not retried automatically; the reviewer re-runs
  extraction.

**Platform**
- Demo identity selector instead of authentication; single-user SQLite with one lock; one
  extraction worker; simulator in the same process. See `SECURITY.md` for the security limits.
- Duplicate detection depends on arrival order (the later document is flagged).
- The audit record of a state change is written in its own transaction right after the change.
