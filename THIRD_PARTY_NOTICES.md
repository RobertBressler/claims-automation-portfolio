# Third-party software

This repository contains only the portfolio's own source code, documentation and synthetic data.
Third-party packages are **not** included; they are installed from PyPI by each project's locked
dependency file (`uv.lock`, `requirements-dev.txt`) or into the Docker images at build time, under
their own licences. Licences below were read from the installed package metadata on 2026-11-30.

## Coverage Signal Desk
Runtime: Python standard library only. Tests: pytest (MIT).

## Claims Workflow Lab - default (text-only) runtime, as installed in its Docker image
| Package | Version | Licence (from package metadata) |
|---|---|---|
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| click | 8.5.1 | BSD-3-Clause |
| fastapi | 0.165.0 | MIT |
| h11 | 0.16.0 | MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| idna | 3.20 | BSD-3-Clause |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| PyYAML | 6.0.4 | MIT License |
| starlette | 1.10.0 | BSD-3-Clause |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.55.0 | BSD-3-Clause |

## Claims Workflow Lab - optional `speech` extra (not installed by default, not in the default image)
| Package | Version | Licence (from package metadata) |
|---|---|---|
| attrs | 26.1.0 | MIT |
| av | 18.1.1 | BSD-3-Clause |
| cffi | 2.1.1 | MIT-0 |
| cloudpickle | 3.1.3 | BSD-3-Clause |
| ctranslate2 | 4.9.1 | MIT |
| dlinfo | 2.0.0 | MIT |
| espeakng-loader | 0.2.4 | not declared in metadata - check the project |
| faster-whisper | 1.2.1 | MIT License |
| filelock | 4.3.2 | MIT |
| flatbuffers | 25.12.19 | Apache Software License |
| fsspec | 2026.9.0 | BSD-3-Clause |
| hf-xet | 1.8.0 | Apache-2.0 |
| httpcore2 | 2.17.0 | BSD-3-Clause |
| httpx2 | 2.17.0 | BSD-3-Clause |
| huggingface_hub | 2.5.0 | Apache Software License |
| joblib | 1.6.0 | BSD-3-Clause |
| kokoro-onnx | 0.6.1 | not declared in metadata - check the project |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| onnxruntime | 1.32.0 | MIT License |
| phonemizer | 3.6.0 | GNU General Public License v3 or later (GPLv3+) |
| protobuf | 7.36.2 | 3-Clause BSD License |
| pycparser | 3.12 | BSD-3-Clause |
| soundfile | 0.14.0 | BSD License |
| tokenizers | 0.23.3 | Apache Software License |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| truststore | 0.10.5 | MIT |

**GPL notice.** The speech extra installs `phonemizer` (GPL-3.0-or-later) and `espeakng-loader`, which
ships the espeak-ng library (GPL-3.0). The portfolio does not distribute these packages - users install
them from PyPI. A Docker image built with `--build-arg SPEECH=1` *would* contain them, so such an image
must not be published unless the GPL obligations (licence text and corresponding source) are met. The
prepared GitHub Container Registry workflow builds only the default, speech-free images.

Speech models are downloaded at first use, not stored in the repository: Whisper `small.en` via
faster-whisper (MIT) and Kokoro v1.0 ONNX voices (Apache-2.0 per the model card).

## Claims Intelligence Gateway - runtime, as installed in its Docker image (includes the optional `anthropic` extra)
| Package | Version | Licence (from package metadata) |
|---|---|---|
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anthropic | 2.15.0 | Apache Software License |
| anyio | 4.16.0 | MIT |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| click | 8.5.1 | BSD-3-Clause |
| docstring_parser | 0.18.0 | MIT License |
| fastapi | 0.165.0 | MIT |
| h11 | 0.16.0 | MIT License |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.17.0 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.17.0 | BSD-3-Clause |
| idna | 3.20 | BSD-3-Clause |
| Jinja2 | 3.1.6 | BSD License |
| jiter | 0.19.0 | MIT |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| opentelemetry-api | 1.45.2 | Apache-2.0 |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| sniffio | 1.3.1 | MIT License; Apache Software License |
| starlette | 1.10.0 | BSD-3-Clause |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.55.0 | BSD-3-Clause |

Development-only tools (not in the images): pytest (MIT), ruff (MIT), Playwright (Apache-2.0).
Optional local model, downloaded by `./cig model-fetch` and never committed: llama.cpp (MIT) and
Qwen2.5-7B-Instruct GGUF (Apache-2.0).

## Docker base images
`python:3.12-slim-bookworm` (Debian packages under their respective licences, including GPL
components) and `ghcr.io/astral-sh/uv` (MIT or Apache-2.0; used only at build time). Publishing images
redistributes these layers; Debian's licence files are present in the images under `/usr/share/doc`.

All four Dockerfiles use `python:3.12-slim-bookworm` (the official Python image on Debian 12) as the base;
the Claims Workflow Lab and Claims Intelligence Gateway Dockerfiles also copy the uv binary from the
official `ghcr.io/astral-sh/uv` image at build time. Images built from these bases contain operating-system and Python runtime
components under their own licences (GPL, LGPL, BSD, PSF and others), whose notices are inside the image
under `/usr/share/doc/*/copyright`.

## Generated, quoted and reference material in this repository
- **Audio fixtures** (`claims-workflow-lab`, 22 OGG files) are synthetic speech generated with the Kokoro
  text-to-speech model (Apache-2.0). They contain no recording of any person.
- **Emergency wording** in the Workflow Lab quotes short phrases from United States government health
  pages, listed with links in `claims-workflow-lab/docs/EMERGENCY_WORDING_SOURCES.md`.
- **Procedure codes.** The sample bills and fee schedule use fictional codes. The frozen holdout documents
  contain nine real procedure code numbers and one ICD-10-CM code with reviewer-written descriptions; no
  American Medical Association descriptors are reproduced. CPT is a registered trademark of the American
  Medical Association.
- **Class codes.** Coverage Signal Desk uses five four-digit workers' compensation class code numbers as
  bare identifiers with generic trade names. NCCI is a trademark of its owner; no manual text is reproduced.
- Product and model names (Qwen, DeepInfra, Whisper, Kokoro, Claude, n8n, llama.cpp) are used only to
  identify the tools; no logos are included.
