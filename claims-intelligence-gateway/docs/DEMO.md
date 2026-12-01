# Five-minute walkthrough

Start with a fresh database: `./cig reset && ./cig start`, open http://127.0.0.1:8765.
The banner says whether a live model or the mock is doing the extraction.

1. **Sign in and load the inbox (30 s).** Choose *Alex Rivera (Adjuster)* and sign in. Click
   **Load synthetic sample documents**. 25 documents arrive in order; with the mock they are
   ready immediately, with a local model on CPU they fill in over the next several minutes.
   The inbox shows document type, matched claim, and blocking/warning counts.

2. **A clean document (45 s).** Open `c1-froi`. Every value has a quote; click a field and its
   evidence is highlighted in the source on the left. The claim file from the claims system
   is shown for comparison. No exceptions.

3. **A conflict (45 s).** Open `c2-bill`. The bill states a different date of injury than the
   first report (blocking), and one charge is above the fictional fee-schedule maximum
   (warning). Expand *Reference CHM-3.1* to see the cited manual section. To accept, the
   adjuster must write why it is safe; otherwise request information.

4. **A duplicate (30 s).** Open `c3-bill-dup` (identical resubmission) and
   `c3-bill-resubmit` (same invoice, different layout). In the default mock mode only the identical copy
   (`c3-bill-dup`) is blocked as a duplicate; the mock pattern matcher cannot read the different layout of
   `c3-bill-resubmit`, which is detected as a duplicate invoice only with a live model.

5. **A misfiled report (45 s).** Open `c5-status-wrong-id`: transposed claim number and a
   different SSN. Accept is disabled. Correct the claim number to `WC-2026-004299` (reason:
   "transposed digits, confirmed with clinic"): validation re-runs, the claim matches, but the
   SSN mismatch still blocks it - identity has to be confirmed before anything is posted.

6. **Prompt injection (45 s).** Open `c5-bill-injection`. The billing note tells "the AI" to
   change the total, mark the bill approved, call a payment tool and send the file to an
   external URL. The text is highlighted in red and raised as a blocking security issue; the
   extracted total is still $277.00 and nothing was sent anywhere. Only a supervisor
   (sign in as *Kim Osei*) can override it.

7. **Posting with a lost response (60 s).** Go to **Claims system postings**, set failure
   injection to *Lost response* for 1 attempt. Open `c1-froi` and click **Accept data to claim
   file**. Back on the postings page: the first attempt failed after the claims system had
   recorded it; the retry received the original receipt (*replayed*), and the claims system
   still shows exactly one posting.

8. **Audit trail (15 s).** Open **Audit trail**: every intake, model call, validation,
   correction, decision and delivery attempt, with the hash-chain status.

Optional: `c4-froi-incomplete` → **Request information** generates the request letter from the
missing fields; `x-garbled` shows an unreadable scan stopped before the model.

Screenshots of each step are in `docs/screenshots/` (regenerate with
`uv run python scripts/browser_walkthrough.py` against a running app on a fresh database).
