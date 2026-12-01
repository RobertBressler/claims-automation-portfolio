# n8n orchestration

Three workflows, each one schedule plus one authenticated HTTP call. Orchestration
stays thin on purpose: scheduling, retries and alerting live in n8n; every business
rule lives in the service and its database constraints.

| Workflow | Schedule (ET, Mon-Fri) | Calls | Safe to replay? |
|---|---|---|---|
| `01-ingest` | 05:45 | `POST /internal/ingest` | Yes - identical files are skipped by SHA-256 |
| `02-cohort` | 06:30 | `POST /internal/cohort` | Yes - a frozen cohort is returned unchanged |
| `03-outbox` | every 5 min, 07:00-19:55 | `POST /internal/outbox` | Yes - idempotency keys on every message |

Setup

1. Import the three JSON files (they import **inactive**).
2. Create an n8n credential of type *Header Auth* named `Coverage Desk bearer token`
   with header `Authorization` and value `Bearer <token>`; the same token goes in the
   service's `COVERAGE_DESK_API_TOKEN` environment variable. The files contain no secret.
3. Set `COVERAGE_DESK_URL` for n8n (for example `http://coverage-desk:8765` on a private
   Docker network). Never publish the service port to the internet.
4. Activate. Any non-2xx response routes to *Alert on failure*, which fails the
   execution so n8n's error workflow / notifications fire.
