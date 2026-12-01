# 60-90 second demo script

Target length: about 75 seconds spoken (roughly 190 words). Record a terminal at a readable font size, from the `coverage-signal-desk/` folder of the repository, with the virtual environment active. All data on screen is synthetic.

| Time | On screen | Say |
|---|---|---|
| 0:00-0:12 | README title and the first paragraph | "This is Coverage Signal Desk, a portfolio project. I spent sixteen years handling workers' compensation claims, and the first question on every claim is: was coverage in force on the date of injury? This project asks that question before the injury, for newly licensed contractors. All data here is synthetic." |
| 0:12-0:22 | Terminal: `python -m coverage_desk demo`, scroll to the `== ingest` and `== cohort` lines | "It ingests licensing and coverage filings, resolves each business to one identity, and works out coverage as of today. Thirteen businesses make today's queue. Every excluded business is counted by reason: covered, inside the filing grace period, held for identity review, or do-not-contact." |
| 0:22-0:42 | The queue table; pause on row 1 (Bluewater Roofing, LAPSED, 75) | "Each row explains its score in plain words: coverage lapsed recently, high-hazard roofing class, licensed twenty-five days ago. A new business isn't flagged until a normal filing lag has passed, and an officer exemption is treated as covering the officers, not the crew." |
| 0:42-0:58 | The `claimed initial contact` and `second claim refused` lines | "One person claims the first contact and gets the phone number. A second claim on the same business is refused. That rule lives in the database as a constraint, and an eight-thread test proves it." |
| 0:58-1:08 | Run `python -m pytest -q`, show the passing line | "Ninety-two automated tests pass, covering the database guarantees, the source-data traps, and the API." |
| 1:08-1:20 | README sections "Human oversight" and "Known limitations" | "The system doesn't decide whether anyone is uninsured, and it never contacts anyone itself. People verify, and ambiguous identities go to a human review queue. It's a demonstration on synthetic data, not a product. The code and tests are in the repository."|

Notes for recording

- Run `python -m pytest -q` once beforehand; it takes about 15 to 20 seconds, so trim the wait in editing.
- The demo prints a timestamp and a temporary working-folder path. Neither matters; crop or ignore.
- Do not show your home directory path in the terminal prompt; use a neutral prompt or crop it.
