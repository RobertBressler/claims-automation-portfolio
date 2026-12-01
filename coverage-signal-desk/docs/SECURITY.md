# Security

## Threat model (summary)

| Threat | Control |
|---|---|
| Unauthenticated job triggering | Bearer token required on every `/internal/*` call; constant-time comparison; 401 with no detail |
| Weak or missing token | Server refuses to start unless `COVERAGE_DESK_API_TOKEN` is set and at least 32 characters |
| Network exposure | Binds to `127.0.0.1` by default; intended for a private network next to the orchestrator only |
| Oversized or malformed requests | 16 KB body cap (413); invalid JSON → 400; unknown paths → 404 |
| Information leakage | No tracebacks in responses (500 carries a correlation id); generic `Server` header; `Cache-Control: no-store` |
| Contact-data spread | Exported sheets mask phone numbers; the full number is released only by a successful ledger claim |
| Contacting someone who opted out | Additive suppression list; `DO_NOT_CONTACT` outcome suppresses business and phone permanently; the ratchet prevents un-suppression |
| Duplicate contact through races or replays | Partial unique index plus claim-and-consume trigger; proven with an 8-thread test |
| Secrets in the repository | No secrets in code, config or workflows (n8n credentials are referenced by name); `.env*` ignored; the CI workflow scans the full git history with gitleaks |
| Supply chain | Zero runtime dependencies; pinned test dependency; GitHub Actions pinned to commit SHAs; least-privilege `contents: read` token |

## Secrets handling

* The only secret is the API token. It comes from the environment at start-up and is
  never logged, printed or written to the database.
* The n8n workflows reference a credential **by name** (`Coverage Desk bearer token`).
  The value lives in n8n's encrypted credential store.
* `.gitignore` excludes `.env`, `.env.*`, databases and CRM output files.

## Data handling

* The repository contains **only synthetic data** (see `data/synthetic/MANIFEST.json`).
  Guard tests fail on any phone number outside the 555-01XX fictional range, any ZIP
  outside the unassigned 000xx range, or any email address.
* Source rows are stored verbatim for audit. In a real deployment that store would sit
  under the same access controls and retention policy as any other PII store.

## Pre-publication scan

Before the first push, the working tree **and the full git history** were scanned for:

* known real credential values (value matching, file names reported only);
* secret patterns (private keys, cloud and API token formats, bearer tokens, connection
  strings);
* private infrastructure references (hostnames, private network address ranges,
  internal service names, personal paths and identities).

The CI workflow repeats a gitleaks scan of the full history on every push.

## Reporting

Please report anything security-relevant privately to the repository owner through GitHub
rather than in a public issue.
