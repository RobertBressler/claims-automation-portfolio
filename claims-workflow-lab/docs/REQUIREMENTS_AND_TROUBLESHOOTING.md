# Requirements, speech models and troubleshooting

Moved out of the README to keep it short. All commands run from `claims-workflow-lab/`.

## Requirements

**No API keys, accounts or paid services are needed.** Everything runs on your machine.

| | Tested | Notes |
|---|---|---|
| Operating system | **Linux x86-64**: an Ubuntu 22.04-based desktop and a clean Debian 13 container | macOS and Windows (WSL2) should work but are **untested**. Native Windows is not supported (`./lab` is a bash script). |
| Python | **3.12** (3.12.13 on the development machine, 3.12.16 in the clean container) | `requires-python` is `>=3.12,<3.13`. You do not need to install it yourself: `uv` downloads it. |
| CPU / RAM | 4 cores and 6 GB RAM available for full speech; less for text-only | See [measured performance](../README.md#measured-results). The app's own peak memory with both speech models loaded was about 2.3 GB. |
| GPU | **Not used and not tested** | `./lab` sets `CUDA_VISIBLE_DEVICES=""`. Speech runs on CPU (int8 Whisper, ONNX Runtime CPU). |
| Disk | about 1.5 GB for the full install; about 0.2 GB text-only | 0.6 GB Python packages + 0.8 GB speech models |
| Browser | Google Chrome 147 | Other browsers untested. |

### System packages

| Tool | Needed for | Required? |
|---|---|---|
| `git`, `bash` | cloning; the `./lab` control script | yes |
| [`uv`](https://docs.astral.sh/uv/) 0.11 or newer | installs Python 3.12 and the locked dependencies | yes |
| `curl` | downloading the Kokoro model files during `./lab setup` | yes for speech; not for text-only |
| `ffmpeg` | **only** `./lab fixtures` (regenerating synthetic audio) and `./lab browser-check` | no |
| Google Chrome | **only** `./lab browser-check` | no |

Audio decoding, `libsndfile` and `espeak-ng` are bundled inside the Python wheels (PyAV, soundfile,
espeakng-loader), so no system audio libraries are required. This was confirmed in a container that had
only `ca-certificates`, `curl` and `git` installed.

Debian / Ubuntu (**tested** in a clean `debian:trixie-slim` container, as root):

```bash
apt-get update && apt-get install -y ca-certificates curl git
curl -LsSf https://astral.sh/uv/install.sh | sh      # then open a new shell, or: export PATH="$HOME/.local/bin:$PATH"
# optional: apt-get install -y ffmpeg
```

macOS with Homebrew (**untested**):

```bash
brew install uv git curl        # optional: brew install ffmpeg
```

### Python dependencies

Pinned in `uv.lock` and installed into a project-local `.venv` with `uv sync --frozen` (which `./lab setup` runs).
Direct dependencies at the locked versions:

| Group | Packages |
|---|---|
| Core | fastapi 0.165.0, uvicorn 0.55.0, pydantic 2.14.4, httpx 0.29.0, pyyaml 6.0.4, python-multipart 0.0.34 |
| `speech` extra (optional) | faster-whisper 1.2.1 (ctranslate2 4.9.1), kokoro-onnx 0.6.1 (onnxruntime 1.32.0), soundfile 0.14.0, av 18.1.1 |
| Development | pytest 9.2.0, playwright 1.65.2 (drives the system Chrome; no browser download) |

`av` is held below 19 because faster-whisper 1.2.1 uses an argument PyAV 19 removed.

### Speech models

Downloaded once by `./lab setup` into `var/models/` inside the project (never committed). **Internet access is
required for setup** (packages and models). No account or token is needed; Hugging Face prints a harmless
"unauthenticated requests" notice. Running fully offline after setup was not tested.

| Model | Source | Size on disk | Licence (as stated upstream - check before reuse) |
|---|---|---|---|
| Whisper `small.en`, CTranslate2 int8 | Hugging Face `Systran/faster-whisper-small.en`, fetched by faster-whisper | 464 MB | MIT (OpenAI Whisper weights; Systran conversion) |
| Kokoro v1.0 `kokoro-v1.0.onnx` + `voices-v1.0.bin` | GitHub release `thewh1teagle/kokoro-onnx` `model-files-v1.1` | 311 MB + 27 MB | Apache-2.0 (Kokoro-82M weights); kokoro-onnx code MIT |

In the clean container, on a fast connection, the full `./lab setup` took about 30 seconds.


## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `./lab: uv is required` or `uv: command not found` | Install uv (see Requirements above) and open a new shell or add `~/.local/bin` to `PATH`. |
| `./lab start` says "not set up yet" | Run `./lab setup` (or `./lab setup --text-only`) first. |
| `./lab start` prints "the app did not start" with `address already in use` | Another program holds port 8741 or 8742. Stop it, or set `CLAIMS_LAB_APP_PORT` / `CLAIMS_LAB_SIM_PORT` in `.env`. `./lab stop` clears a previous copy of this app. |
| Model download fails or `./lab setup` stops part-way | Check the connection and re-run `./lab setup`; finished files are kept and partial ones are replaced. Behind a proxy, set `HTTPS_PROXY`. |
| Health shows `"speech_enabled": false` | The reason is in `speech_disabled_reason`: speech switched off, speech packages not installed (`./lab setup`), or models missing (`./lab setup`). |
| Health shows `"speech_ready": false` for a long time | Models are still loading on a slow machine; `var/logs/app.log` shows progress. `speech_error` is filled in if loading failed. |
| "Sign in" seems to do nothing / "wrong demo PIN" | The PIN is the whole string `demo-1234`, including `demo-`. |
| "This page cannot use the microphone here" | The page was opened over plain HTTP on a network address. Use `http://localhost:8741`, an SSH tunnel, or HTTPS. |
| "Microphone permission was denied" | Allow the microphone for the site in the browser's address bar, then press **Turn microphone on** again. Typing and fixtures still work. |
| "No microphone was found" / "in use by another application" | Check the operating system's input device, or close the other application. |
| No sound from prompts | The browser blocked autoplay: press **Play prompt again**. Check the tab is not muted. Prompt text is always shown. |
| The voice cuts itself off | Speaker sound is triggering the interrupt feature. Use headphones or untick "Let me interrupt the voice by speaking". |
| "Sorry, I didn't catch that clearly" | The recogniser flagged the audio as uncertain. Speak closer to the microphone or reduce background noise; after three attempts the interview hands off to a person by design. |
| A claim cannot be approved | The reasons are listed in the claim's approval panel (missing core fields, open conflicts, escalations without a disposition). |
| Delivery stays "retry scheduled" or "failed exhausted" | A simulator fault is switched on in **Demo controls**, or the simulator is not running (`./lab status`). |
| `./lab browser-check` fails to launch | It needs Google Chrome installed (`google-chrome` on Linux) and `ffmpeg`. |
| Speech is very slow | Lower `CLAIMS_LAB_STT_THREADS` to the number of real cores, or set `CLAIMS_LAB_STT_MODEL=base.en` (smaller; not tested end to end). |

Logs are in `var/logs/app.log` and `var/logs/sim.log`.


## What was and was not verified

Verified from a **fresh clone in a clean Debian 13 container** (only `ca-certificates`, `curl`, `git` and `uv`
added; Python 3.12.16 installed by uv):

- `./lab setup --text-only`, `CLAIMS_LAB_SPEECH=off ./lab start`, `./lab seed`, a typed interview turn, `./lab test` (212 passed)
- `./lab setup` (full), `./lab start`, speech becoming ready, `./lab seed`, spoken turns from the fixture recordings
  transcribed and routed, `./lab test` (212 passed), `./lab test-audio` (9 passed), `./lab scenarios` (12 of 12),
  `./lab schemas` (no differences), `./lab stop`, `./lab reset`

Verified on the development machine only (Ubuntu 22.04-based, Chrome 147): the browser check, including the microphone
path through Chrome's fake capture device, playback, interruption and the two-window staff chat.

**Not verified:** macOS, Windows/WSL2, ARM processors, any GPU, browsers other than Chrome, the Homebrew commands
above, running offline after setup, `./lab fixtures` and `./lab browser-check` on a clean machine, and a physical
microphone or audible speakers in an automated test.

