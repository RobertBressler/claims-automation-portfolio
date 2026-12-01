# Running the portfolio with Docker

All three applications and a small landing page run from one Compose file. Nothing depends on the
author's machines or accounts; the demonstrations need no API keys.

## Quick start

```bash
docker compose up -d --build          # build images, start, and wait for health checks
docker compose ps                     # all four services should show "(healthy)"
# open http://127.0.0.1:8700
docker compose down                   # stop (data volumes are kept)
docker compose down -v                # stop and delete the demo data
```

| Service | Address | What you see |
|---|---|---|
| Landing page | http://127.0.0.1:8700 | Links to everything below, plus the Coverage Signal Desk demo output |
| Coverage Signal Desk | http://127.0.0.1:8701/health | Command-line tool and token-protected API (no web UI by design). On first start the container runs the synthetic end-to-end demo; its output and the verification queue CSV are on the landing page. The API token is generated on first start: `docker compose exec coverage-signal-desk cat /data/api-token` (or set `COVERAGE_DESK_API_TOKEN` before starting). |
| Claims Workflow Lab | http://127.0.0.1:8741 | Intake workbench and interview, text-only. Five fictional reports (forming four claims) are loaded on first start. Sign in as `r.alvarez` with PIN `demo-1234` (fictional, shown on the page). |
| Claims Intelligence Gateway | http://127.0.0.1:8765 | Mock mode: sign in, load the synthetic samples, follow `claims-intelligence-gateway/docs/DEMO.md`. |

Every port is published on **127.0.0.1 only**. Containers run as a non-root user with a read-only
root filesystem, all Linux capabilities dropped and `no-new-privileges`. Each service has a health
check. Base images are pinned by digest; Python packages come from each project's lock file.

If `docker compose up` fails with "all predefined address pools have been fully subnetted", add the
subnet override: `docker compose -f docker-compose.yml -f docker-compose.subnet.yml up -d --build`.

## Live AI in the Claims Intelligence Gateway

**Hosted model with your own key.** Copy `claims-intelligence-gateway/.env.example` to
`claims-intelligence-gateway/.env` (git-ignored), then set, for example:

```
CIG_LLM_PROVIDER=openai_compatible
CIG_LLM_BASE_URL=https://api.deepinfra.com/v1/openai
CIG_LLM_MODEL=Qwen/Qwen3-235B-A22B-Instruct-2507
CIG_ALLOW_REMOTE_LLM=true
CIG_LLM_API_KEY=<your key>
```

and run `docker compose up -d`. Any OpenAI-compatible endpoint works; Claude works with
`CIG_LLM_PROVIDER=anthropic` (adapter tested only against a stubbed transport). The key is read
from the env file by Docker at start; it is not built into the image. Synthetic documents only -
remote providers receive the document text.

**Model server on this computer (Linux).** Start an OpenAI-compatible server on 127.0.0.1 (for
example `cd claims-intelligence-gateway && ./cig model-fetch && ./cig model-start`, about 4.7 GB of
downloads), then:

```bash
docker compose -f docker-compose.yml -f docker-compose.local-llm.yml up -d
```

The gateway container then shares the host network so it can reach 127.0.0.1 (it still listens on
127.0.0.1 only). On Docker Desktop, set `CIG_LLM_BASE_URL=http://host.docker.internal:<port>/v1`
in the `.env` file instead; the server must listen on an address Docker can reach.

## Speech in the Claims Workflow Lab (optional)

```bash
cd claims-workflow-lab && ./lab setup && cd ..     # downloads the speech models on the host, ~0.8 GB
docker compose -f docker-compose.yml -f docker-compose.speech.yml up -d --build
```

This builds a larger image with the speech packages and mounts `claims-workflow-lab/var/models`
read-only. That image contains GPL-licensed components (see `THIRD_PARTY_NOTICES.md`) and should
not be published.

## What was tested, and how

Tested on 2026-11-30 on one machine: Linux x86_64 (amd64), Docker Engine 29.4.2, Compose 5.1.3.

| Check | Result |
|---|---|
| `docker compose build --no-cache --pull` | all four images built |
| `docker compose up -d --wait` | all four services healthy, ports bound to 127.0.0.1 only |
| Gateway five-minute browser walkthrough (mock) against the container | passed, no browser console errors |
| Landing page, Coverage Signal Desk demo output, Workflow Lab pages and signed-in workbench in a browser | loaded, seeded queue visible, no console errors |
| Coverage Signal Desk API without a token | refused (401) |
| Gateway with a hosted model inside the container (your-own-key configuration) | one document extracted correctly |
| `docker-compose.local-llm.yml` (host network) | gateway reached an OpenAI-compatible endpoint on 127.0.0.1 - verified with a stand-in endpoint, not a real model |
| `docker-compose.speech.yml` | speech ready; the Workflow Lab browser check (synthetic audio through real recognition) passed 25/25 in the container |
| Image contents | no credentials, private paths or `.env`/database/key files; all run as non-root |

**Not tested:** macOS, Windows, Docker Desktop, arm64 (Apple silicon), Podman; the
`host.docker.internal` route on Linux (on the test machine the host firewall blocks connections from
containers to the host); downloading speech models inside a container; a real local model through
Docker (the local model itself was tested outside Docker); the GitHub Actions workflows (prepared,
never run).

## Size and resources (measured on the test machine)

| Image | Size | Memory when idle |
|---|---|---|
| landing | 124 MB | ~16 MB |
| coverage-signal-desk | 124 MB | ~18 MB |
| claims-workflow-lab (text-only) | 220 MB | ~82 MB |
| claims-workflow-lab (speech) | 1.08 GB + ~0.8 GB models | ~1.6 GB with models loaded |
| claims-intelligence-gateway | 244 MB | ~49 MB |

The four default images share the same Python base layer (124 MB), so total disk use is well under
the sum. The default stack needs no GPU and uses well under 1 GB of RAM.

**First-run downloads:** the `python:3.12-slim-bookworm` base image (124 MB unpacked) and the uv
build-tool image (about 25 MB compressed), then the Python packages from each lock file (installed
size 24 MB for the Workflow Lab and 62 MB for the Gateway; Coverage Signal Desk has none). The speech
packages install to 458 MB. Nothing is downloaded at run time in the default configuration. The
pinned base image is published for several architectures, including arm64, but only amd64 was tested.

## Images on GitHub Container Registry

`.github/workflows/ghcr-publish.yml` can publish the four default images, but only when started by
hand from the Actions tab. It has never been run, and no images are published.
