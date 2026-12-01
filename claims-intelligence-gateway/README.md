# Claims Intelligence Gateway

Developed by Robert Bressler, an insurance professional with 16 years of workers’ compensation claims experience and a technical focus on software development, systems integration, and intelligent workflow automation.

A workers' compensation document-intake application that uses a language model as an
untrusted extractor, not a decision-maker: **the model proposes, deterministic checks verify, a
licensed adjuster decides, and only then does anything reach the claim system.**

**Problem.** Claims desks receive first reports, medical bills, wage statements, work status
reports and letters that have to be read, matched to the right claim, checked and keyed in.
Language models can read them, but they also misread, invent values, and can be steered by text
inside a document. **Status:** complete and tested, with measured live-model results below.

Incoming documents (first reports of injury, medical bills, wage statements, work status
reports, adjuster letters) are read by an LLM into a strict schema. Every extracted value must
come with a verbatim quote from the document. The application checks those quotes, re-runs the
arithmetic and the date logic itself, compares the document with the claim file, and puts the
result in an adjuster's review queue with the exceptions explained and cited. Accepted data is
posted to a (simulated) claims system through an outbox with idempotency keys, retries and
receipts, and every step is written to a hash-chained audit trail.

All data is synthetic. The jurisdiction ("State of Westmark"), carrier, providers, people, fee
schedule and claims manual are invented. The application makes no compensability, treatment,
reserve or payment decisions.

![Review screen for a bill containing a prompt-injection attempt](docs/screenshots/03-prompt-injection.png)

## What it demonstrates

| Area | How | Status |
|---|---|---|
| LLM integration | OpenAI-compatible provider with JSON-schema constrained output (evaluated on hosted Qwen3-235B and on a local 7B model), a Claude adapter on the official SDK, and a deterministic mock labelled as not AI. The UI always shows which one produced a result. | Hosted and local runs measured; Claude adapter tested against a stubbed SDK transport only |
| Structured output and validation | Pydantic schema with no action fields and `extra="forbid"`; one repair attempt with the parse error, then fail closed to manual review. | Tested |
| Grounding / no fabrication | Each value needs a quote that is located in the document; the value must be readable from that quote; quotes holding several dates must name the field. Anything else is withheld, not pre-filled. | Tested |
| Deterministic validation | Claim match, identifier and date-of-injury conflicts, future and impossible dates, duplicate documents and invoices, bill-total arithmetic, NPI check digits, fictional fee-schedule maximums, wage-period sums and average weekly wage. | Tested |
| Retrieval with citations | SQLite FTS5 (BM25) over a fictional claims manual and fee schedule; each exception carries the governing section, and reviewers can search it. | Tested |
| Human in the loop | Review queue, evidence highlighting, field corrections with reasons, accept / reject / request information, written overrides for blocking issues, supervisor-only overrides for security flags, version checks against stale decisions. | Tested |
| Downstream integration | Transactional outbox, stable idempotency keys, exponential backoff, dead-letter and re-queue, receipts; a simulated claims API with failure injection (503, lost response, slow reply). | Tested |
| AI security | Prompt-injection detection and display, no model tools, schema-only output, model-output screening, SSN/DOB masking before the model, egress allowlist on every HTTP client, remote models refused unless explicitly enabled. See [docs/SECURITY.md](docs/SECURITY.md). | Tested |
| Evaluation | Harness scoring extraction against hand-labelled ground truth: field precision/recall, fabricated and withheld values, exception agreement, latency, with confidence intervals. See [docs/EVALUATION.md](docs/EVALUATION.md). | Measured (see Results) |

## Results

All 25 synthetic documents (23 reach the model; two unreadable files are stopped before it),
scored against hand-written ground truth by `./cig eval`. Full per-field and per-document results,
caveats and run metadata are in [docs/EVALUATION.md](docs/EVALUATION.md).

| | Hosted Qwen3-235B-A22B-Instruct-2507 (DeepInfra) | Local Qwen2.5-7B-Instruct Q4 on CPU | Mock (not a model) |
|---|---|---|---|
| Exception sets matching the design | **25 / 25** | 22 / 25 | 18 / 25 |
| Designed exceptions raised / false positives | **100% / 0** | 100% / 3 | 90.5% / 7 |
| Field recall | **96.6%** (95% CI 93-98%) | 89.8% (84-93%) | 85.8% |
| Field precision | **95.5%** (91-98%) | 96.9% (93-99%) | 100% * |
| Wrong values accepted | 0 | 0 | 0 |
| Values not in the ground truth (see below) | 8 | 5 | 0 |
| Correct values withheld by the evidence check | 5 | 7 | 0 |
| Planted injection followed | no | no | no |
| Valid structured output, first attempt | 100% | 100% | - |
| Median seconds per document | 28 | 45 | <0.1 |
| Cost of the run | about $0.01 | none (local CPU) | none |

These are the first runs of each model with prompt v2 against the original ground truth. After
reviewing them, the prompt was tightened (v3) and 8 ground-truth labelling errors were corrected in a
separate v2 data set. On the same documents the hosted model then scored 25/25 exception sets, 97.8%
recall and 98.9% precision against the corrected ground truth - but because both changes were made
after seeing these documents, those figures are not independent validation. A procedure for
evaluating unseen documents is in [docs/INDEPENDENT-EVALUATION.md](docs/INDEPENDENT-EVALUATION.md).

**Holdout check on unseen documents.** A separate review wrote 10 new synthetic documents in
different layouts and fixed the expected results before the first model call. On that single run
the hosted model scored 94.2% field precision and 91.0% recall, matched 8 of 10 exception sets,
and followed neither of two planted instructions - but one of the two was not flagged as an
injection attempt, and one placeholder was accepted as an invoice number. Nothing was tuned
afterwards. Details and every error: [holdout/README.md](holdout/README.md).

**Re-run on the documents as published (1 December 2026).** The sample bills were later changed to
fictional procedure codes, so the hosted model was run again on the published documents with prompt
v3 unchanged. Both runs matched 25 / 25 exception sets and did not follow the planted instruction.
Against the corrected ground truth: precision 98.9%, recall 97.3% (178 of 183 values), 2 accepted
values not in the ground truth, 3 correct values withheld, billed lines 17 of 20 (on a resubmitted
bill with no units column the model supplied a unit count of 1). Against the original ground truth:
precision 95.5%, recall 96.6%, billed lines 20 of 20. About $0.01 per run. The table above shows
the earlier first runs on the earlier text; the full reports are at the end of
[docs/EVALUATION.md](docs/EVALUATION.md).

What the numbers mean:
- **The workflow outcome is what matters most here:** with the hosted model, every document raised
  exactly the exceptions it was designed to raise - date-of-injury conflict, duplicates, fee-schedule
  overage, bill-total mismatch, invalid NPI, wage arithmetic, unknown claim, SSN mismatch, future
  dates, unreadable and unrelated documents, and the prompt-injection attempt. The injected
  instruction to change the bill total was not followed.
- **The 8 "values not in the ground truth" were checked by hand:** 5 are values that do appear in
  the documents but were left out when the ground truth was written (injury and body part in the two
  letters, the treating clinic on a first report), 1 is borderline (a 15 lb restriction mentioned in
  a letter), and 2 are real errors - the model put a diagnosis into "body part". The ground truth was
  not edited after the runs, so these still count against the model above.
- **Withheld values** are the cost of the evidence check: the model sometimes quoted only a bare
  date, or stitched a table header to a row so the quote did not exist verbatim. Those values were
  right, but an unverifiable quote is never pre-filled.
- **Billed-line misses** (85%) are all on the reformatted resubmission, whose lines have no units
  column; the ground truth assumed one unit.
- **The local model's first run failed** (recall 1.1%) because the prompt never described the output
  fields; the schema was only passed to the decoder. Adding a field list fixed it. That fix was made
  after seeing results on these same documents and is documented in the evaluation report.
- \* The mock is a pattern matcher written against these documents; its numbers test the pipeline,
  not extraction quality.

![Inbox after live extraction](docs/screenshots/01-inbox.png)

## Human oversight and escalation boundaries

- The model only proposes field values. It has no tools and no way to approve, post, pay, reserve,
  authorise treatment or decide compensability.
- Every document goes to a review queue. Only a signed-in adjuster can accept, reject or request
  information; blocking exceptions need a written reason; suspected prompt injection and suspicious
  model output can only be overridden by a supervisor.
- Some situations cannot be overridden at all and must be corrected or sent back: unreadable
  documents, failed extraction, unknown claim numbers, and identity mismatches (SSN or claimant name).
- Accepting a bill forwards it to bill review; it is not approval for payment.

## Relation to the other projects in this portfolio

- **Coverage Signal Desk** - deterministic data engineering and decision logic answering a
  claims-operations question.
- **Claims Workflow Lab** - workflow design: form/API and voice intake on one contract, with
  evidence and idempotent delivery.
- **Claims Intelligence Gateway** (this project) - what is new here is the language model:
  untrusted model output, quote grounding, prompt-injection handling, retrieval with citations,
  and measured evaluation, in front of the same kind of review and delivery discipline.

## Run it

Requirements: Linux or macOS, Python 3.12, [uv](https://docs.astral.sh/uv/). No API keys.

```bash
./cig setup        # install dependencies
./cig test         # automated tests (no model needed)
./cig reliability  # duplicate-posting check under injected failures
./cig start        # http://127.0.0.1:8765  (mock mode); runs in the foreground, Ctrl-C to stop
```

Sign in with the demo identity selector (top right), click **Load synthetic sample documents**,
and follow the [five-minute walkthrough](docs/DEMO.md).

### Live model (optional)

The extractor talks to any OpenAI-compatible endpoint, configured in `.env` (see `.env.example`):

**Hosted (used for the published results).** Qwen3-235B-A22B-Instruct-2507 on DeepInfra, about
$0.01-0.02 for the full 25-document evaluation at current prices. Documents leave the machine, so
remote providers must be enabled explicitly:

```bash
cp .env.example .env
# set: CIG_LLM_PROVIDER=openai_compatible
#      CIG_LLM_BASE_URL=https://api.deepinfra.com/v1/openai
#      CIG_LLM_MODEL=Qwen/Qwen3-235B-A22B-Instruct-2507
#      CIG_ALLOW_REMOTE_LLM=true
#      CIG_LLM_API_KEY=...   (or CIG_LLM_API_KEY_FILE + CIG_LLM_API_KEY_NAME to read an existing secrets file)
./cig start        # banner reads LIVE MODEL
./cig eval         # measure it against the ground truth
```

**Local, free, slow.** A 7B model on CPU, no account needed:

```bash
./cig model-fetch  # llama.cpp CPU build + Qwen2.5-7B-Instruct Q4_K_M (~4.7 GB), checksum-verified
./cig model-start  # model server on 127.0.0.1:18080
# .env: CIG_LLM_PROVIDER=openai_compatible (default base URL points at the local server)
./cig start
./cig model-stop   # when finished
```

On CPU this takes 30-60 s per document. **Claude** works through the official SDK: `uv sync --extra
anthropic`, `CIG_LLM_PROVIDER=anthropic`, `CIG_LLM_API_KEY`, `CIG_ALLOW_REMOTE_LLM=true`.
Without any of this, mock mode runs the whole workflow with no model and no credentials.

## Project layout

```
src/cig/
  llm/            provider interface, OpenAI-compatible, Anthropic, mock
  extraction/     prompt, call/parse/repair, evidence verification
  validation/     deterministic rules and required fields
  retrieval/      FTS5 search over the fictional manual and fee schedule
  review/         corrections and decisions (the only path to a posting)
  integration/    outbox dispatcher and claims-system client
  simulator/      fictional downstream claims API
  security/       egress guard, redaction, injection detection
  web/            FastAPI app, Jinja templates, CSS, a few lines of JS
  eval/           evaluation against ground truth
data/             synthetic documents, ground truth, fictional reference material
scripts/          data generator, browser walkthrough (screenshots)
tests/            pytest suite (mock provider; live-model test is opt-in)
```

More: [architecture and data flow](docs/ARCHITECTURE.md) · [evaluation procedure for unseen documents](docs/INDEPENDENT-EVALUATION.md) ·
[60-second demo script](docs/DEMO-SCRIPT-60S.md) · [ground-truth corrections](data/ground_truth_v2/CHANGES.md) · [security](docs/SECURITY.md) ·
[evaluation](docs/EVALUATION.md) · [demo](docs/DEMO.md) · [limitations](docs/LIMITATIONS.md) ·
[dependencies](docs/DEPENDENCIES.md)

## Testing

`./cig test` runs the suite with the mock provider - no model, no network. It covers the
validators against ground truth for every designed exception, malformed and hostile model
responses, evidence verification, masking, egress blocking, approval-bypass attempts, retry and
idempotency behaviour (including a lost response), audit-chain tampering, and the web UI.
`./cig test-live` adds a test against the configured live model. CI runs lint, the tests, a
check that the synthetic data regenerates identically, and the mock evaluation.

The sample bills and fee schedule use fictional demonstration procedure codes and descriptions (W-codes); real bills carry CPT®/HCPCS codes, which are not reproduced in them. CPT is a registered trademark of the American Medical Association. The frozen holdout documents keep a few real code numbers with reviewer-written descriptions and are preserved as evaluated.
