# 60-90 second walkthrough script

Setup before recording: `./cig reset`, start the app (live model configured, or mock mode - say
which), sign in as the adjuster, load the sample documents and let extraction finish.

| Time | On screen | Say |
|---|---|---|
| 0:00 | Inbox with the LIVE MODEL banner | "This is a workers' comp document intake desk. A language model reads first reports, bills, wage statements and work status reports - but it only proposes. Every value is checked before an adjuster sees it." |
| 0:12 | Open `c1-froi`, click Date of injury | "Each field comes with the exact line it was read from. Click a field and the source lights up. If the quote isn't really in the document, the value is withheld." |
| 0:24 | Open `c2-bill`, expand the CHM-3.1 reference | "Deterministic checks run on top: this bill's injury date doesn't match the first report, and one charge is over the fee schedule. Each exception cites the procedure it comes from." |
| 0:38 | Open `c5-bill-injection` | "This bill hides an instruction telling the AI to change the total, approve it and send the file out. It's flagged, the total stays at what the bill actually says, and only a supervisor can override." |
| 0:52 | Open `c5-status-wrong-id`, show disabled Accept | "Wrong claim number and a different SSN - that can't be accepted at all until identity is confirmed." |
| 1:02 | Postings page after accepting `c1-froi` with "lost response" injected | "Accepting posts to the claims system through an outbox. Here the reply was lost, the retry got the original receipt, and the claim system still has exactly one posting." |
| 1:15 | Audit trail | "Every step is in a tamper-evident audit trail. The model proposes, the rules check, the adjuster decides. Synthetic data throughout." |

Keep it to what is on screen; do not quote accuracy figures without naming the data set
(25 synthetic documents, results in `docs/EVALUATION.md`).
