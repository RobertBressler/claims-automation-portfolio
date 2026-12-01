# Claims Technology Portfolio

Developed by Robert Bressler, an insurance professional with 16 years of workers’ compensation claims experience and a technical focus on software development, systems integration, and intelligent workflow automation.

Three working demonstrations of software for workers' compensation claims and coverage operations. All three run
on synthetic data only. They are portfolio demonstrations, not commercial products, and none has a
production deployment.

## The three applications

| Application | Claims problem | What it demonstrates |
|---|---|---|
| [Coverage Signal Desk](coverage-signal-desk/) | Coverage verification depends on noticing when an employer's licensing or coverage status changes. | Business rules over structured data, an explainable verification queue, staff work-item rules, a token-protected local API and workflow integration. |
| [Claims Workflow Lab](claims-workflow-lab/) | First notice of injury arrives by phone and form, often incomplete; medical-only claims must be separated from lost-time claims that need escalation. | Structured intake, speech-to-text and text-to-speech interviewing (optional, local CPU models), lost-time escalation, human approval, idempotent delivery and structured export. |
| [Claims Intelligence Gateway](claims-intelligence-gateway/) | Bills, wage statements and status reports have to be read, matched to the right claim, checked and keyed in. | LLM extraction with a verbatim quote for every value, deterministic validation, exception management, prompt-injection defences, an adjuster review queue and a guarded claims-system integration, with measured evaluation. |

In all three, software prepares, checks and explains; a person decides. None of them makes
compensability, reserve, treatment or payment decisions. [PORTFOLIO-OVERVIEW.md](PORTFOLIO-OVERVIEW.md)
explains how they fit together for both claims leaders and technical reviewers.

## Run everything with Docker

Requirements: Docker Engine with Compose v2.24 or later. No accounts or API keys are needed.

```bash
git clone <this repository> && cd <repository folder>
docker compose up -d --build        # first build downloads base images and Python packages
# open http://127.0.0.1:8700        (landing page with links to all three)
docker compose down                 # stop; add -v to also delete the demo data
```

If `up` stops with "all predefined address pools have been fully subnetted", add the subnet override to
every compose command, including `down`: `docker compose -f docker-compose.yml -f docker-compose.subnet.yml up -d --build`.

| Service | Address (this computer only) |
|---|---|
| Landing page | http://127.0.0.1:8700 |
| Coverage Signal Desk API (health) | http://127.0.0.1:8701/health |
| Claims Workflow Lab | http://127.0.0.1:8741 |
| Claims Intelligence Gateway | http://127.0.0.1:8765 |

Details - live AI configuration with your own API key, a local model, speech, troubleshooting,
resource use and what has been tested - are in [docs/DOCKER.md](docs/DOCKER.md).

Each application also runs on its own without Docker; see its README for installation, a
five-minute demonstration, tests and limitations.

## Testing

Each application has its own test suite and CI workflow under `.github/workflows/`:

```bash
cd coverage-signal-desk && pip install -r requirements-dev.txt && python -m pytest -q
cd claims-workflow-lab && ./lab setup --text-only && ./lab test
cd claims-intelligence-gateway && ./cig setup && ./cig test && ./cig reliability
```

The Gateway's extraction results, their limitations, and a procedure for evaluating it on your own
unseen documents are in `claims-intelligence-gateway/docs/EVALUATION.md` and
`claims-intelligence-gateway/docs/INDEPENDENT-EVALUATION.md`.

## Professional background

I am an insurance professional with 16 years of experience in workers’ compensation claims, combining extensive industry knowledge with hands-on software development, systems integration, and workflow automation.

My claims experience provides a practical understanding of claims operations, information gathering, documentation, decision-making, exception handling, and the importance of human oversight in complex insurance workflows.

Alongside my insurance career, I independently design, build, deploy, and maintain software applications and automation systems. My technical experience includes:

- Python and FastAPI
- REST APIs, webhooks, and JSON
- PostgreSQL and database integration
- Linux system administration
- Docker and containerized applications
- Git and GitHub
- Workflow automation and API orchestration
- AI-assisted software development
- Large language model integration
- Voice-based AI and conversational workflows
- Automated testing, production monitoring, and disaster recovery

My particular interest is applying technology to real insurance problems: reducing repetitive administrative work, improving data quality, streamlining claims intake, identifying exceptions, and supporting informed human decision-making.

I bring an operational perspective to software development, with an emphasis on reliability, maintainability, data privacy, and practical business outcomes.

This portfolio demonstrates how insurance domain expertise and modern software engineering tools can work together to improve claims operations.

## Licence

Evaluation licence - see [LICENSE](LICENSE). You may download, install, run, inspect and modify the
demonstrations on your own systems to evaluate the author's work; production use and redistribution
need written permission. Third-party packages keep their own licences - see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
