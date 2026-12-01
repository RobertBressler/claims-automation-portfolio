# 60-90 second demo script

Setup (before recording): `./lab reset && ./lab start && ./lab seed`. Workbench signed in as `r.alvarez` / `demo-1234` in one
window, `/interview` in another. Text-only mode works for every step (type instead of speaking, or use the fixture
buttons when speech is on). Everything shown is synthetic.

| Time | On screen | Narration |
|---|---|---|
| 0:00 | Workbench home with the "SYNTHETIC DEMO" banner. | "This is a synthetic workers' compensation intake demo. I spent sixteen years adjusting claims; the question here is how to automate intake without losing information or skipping a person." |
| 0:12 | Open the *Dana Sample* claim with 3 conflicts. Point at the conflicting injury dates and the "unknown" work-restrictions row. | "Two carrier formats feed one claim model. They disagree on the injury date, so nothing is overwritten: both values keep their source and evidence. 'Unknown' stays unknown; it is never turned into 'no'." |
| 0:30 | Click **Submit**; the refusal message appears. Accept a value, then **Approve** and **Submit**; show the receipt. | "The server refuses to submit until a named reviewer resolves conflicts and approves. Delivery is idempotent, so a retry after a timeout still produces one record." |
| 0:48 | Caller window: **Start**, answer "yes", then say or type "I haven't missed work, I'm using vacation days." | "In the voice interview, speech is transcribed locally and checked against escalation rules after every answer. Time off covered by vacation days still gets flagged for a person to review, so..." |
| 1:03 | Interview pauses; workbench shows the handoff. Click **Accept** and send one chat message. | "...the interview stops, records missed work as unknown, and hands off to a person. Only a staff member's documented disposition clears it." |
| 1:15 | Show the README limitations heading or the "SYNTHETIC DEMO" banner. | "Interpretation is deterministic rules, not a language model, and the handoff is a local text chat, not a phone transfer. It is a portfolio demonstration, tested on synthetic data only." |

Total about 80 seconds at a normal speaking pace.
