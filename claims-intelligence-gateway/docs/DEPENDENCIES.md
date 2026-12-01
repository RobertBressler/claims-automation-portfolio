# Dependencies

Pinned in `uv.lock`; install with `uv sync` (add `--extra anthropic` for the Claude provider).

| Package | Why |
|---|---|
| fastapi, uvicorn | Web application and server |
| pydantic | Extraction schema, validation, JSON Schema generation |
| httpx | HTTP client for the model and the claims system (wrapped by the egress guard) |
| jinja2 | Server-rendered HTML templates |
| python-multipart | Form and file uploads |
| anthropic *(optional extra)* | Official SDK for the Claude provider |
| pytest, ruff *(dev)* | Tests and lint |
| playwright *(dev)* | Browser walkthrough and screenshots (`scripts/browser_walkthrough.py`); falls back to an installed Chrome |

Standard library only for SQLite (including FTS5 full-text search), hashing/HMAC, and CSV.

**Local model (optional, downloaded by `./cig model-fetch`, never committed)**

| Component | Version | Source | Licence |
|---|---|---|---|
| llama.cpp `llama-server`, CPU build | release `b12844`, SHA-256 checked | github.com/ggml-org/llama.cpp | MIT |
| Qwen2.5-7B-Instruct, GGUF Q4_K_M (4.7 GB) | SHA-256 checked | huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF | Apache-2.0 |

No paid services or API keys are needed. The JavaScript is a few lines of plain browser code;
there is no front-end build step.
