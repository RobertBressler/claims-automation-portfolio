"""Runtime settings. Everything lives under the project directory by default."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str) -> str:
    return os.environ.get(f"CLAIMS_LAB_{name}", default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(ROOT / "var"))))
    app_port: int = int(_env("APP_PORT", "8741"))
    sim_port: int = int(_env("SIM_PORT", "8742"))
    sim_base_url: str = ""
    rules_path: Path = ROOT / "config" / "escalation_rules.v1.yaml"
    reviewers_path: Path = ROOT / "config" / "reviewers.demo.yaml"
    fixtures_dir: Path = ROOT / "fixtures"

    # Downstream delivery (simulated claims-system API)
    delivery_timeout_s: float = float(_env("DELIVERY_TIMEOUT_S", "3"))
    delivery_max_attempts: int = int(_env("DELIVERY_MAX_ATTEMPTS", "4"))
    delivery_backoff_s: tuple[float, ...] = (2.0, 5.0, 15.0)
    policy_timeout_s: float = float(_env("POLICY_TIMEOUT_S", "2"))

    # Human handoff
    handoff_accept_timeout_s: float = float(_env("HANDOFF_ACCEPT_TIMEOUT_S", "60"))
    claimant_disconnect_s: float = float(_env("CLAIMANT_DISCONNECT_S", "20"))

    # Speech (CPU only; models are stored under var/models)
    stt_model: str = _env("STT_MODEL", "small.en")
    stt_threads: int = int(_env("STT_THREADS", str(min(8, os.cpu_count() or 2))))
    tts_voice: str = _env("TTS_VOICE", "af_heart")
    speech: str = _env("SPEECH", "auto")      # auto | off  (off = text-only demo, no speech packages or models needed)

    background_workers: bool = _env("BACKGROUND_WORKERS", "1") == "1"

    def __post_init__(self) -> None:
        if not self.sim_base_url:
            self.sim_base_url = _env("SIM_BASE_URL", f"http://127.0.0.1:{self.sim_port}")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "claims_lab.sqlite3"

    @property
    def sim_db_path(self) -> Path:
        return self.data_dir / "sim_systems.sqlite3"

    @property
    def models_dir(self) -> Path:
        return Path(_env("MODELS_DIR", str(ROOT / "var" / "models")))

    @property
    def tts_cache_dir(self) -> Path:
        return self.data_dir / "tts_cache"

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"
