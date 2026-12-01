"""Runtime configuration from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing environment wins."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def host_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.hostname}:{parts.port}" if parts.port else (parts.hostname or "")


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "mock"
    llm_base_url: str = "http://127.0.0.1:18080/v1"
    llm_model: str = "qwen2.5-7b-instruct-q4_k_m"
    llm_api_key: str = ""
    llm_timeout_s: float = 600.0
    allow_remote_llm: bool = False
    claims_api_base: str = "http://127.0.0.1:8765/sim"
    claims_api_token: str = "local-demo-integration-token"
    extra_allowed_hosts: tuple[str, ...] = ()
    data_dir: Path = field(default_factory=lambda: ROOT / "var")
    as_of: date | None = None  # fixed "today" for reproducible validation; None = real date

    @property
    def db_path(self) -> Path:
        return self.data_dir / "gateway.sqlite3"

    @property
    def claims_db_path(self) -> Path:
        return self.data_dir / "claims_system.sqlite3"

    @property
    def allowed_hosts(self) -> frozenset[str]:
        hosts = {host_of(self.claims_api_base)}
        if self.llm_provider == "openai_compatible":
            hosts.add(host_of(self.llm_base_url))
        if self.llm_provider == "anthropic":
            hosts.add("api.anthropic.com")
        hosts.update(h for h in self.extra_allowed_hosts if h)
        return frozenset(hosts)

    def today(self) -> date:
        return self.as_of or date.today()


def _key_from_file(path: str, name: str) -> str:
    """Read one KEY=VALUE entry from an existing secrets file, so the key is never copied into this project."""
    try:
        for line in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().removeprefix("export ").partition("=")
            if sep and k.strip() == name:
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def load_settings(**overrides) -> Settings:
    _load_dotenv(ROOT / ".env")
    env = os.environ
    as_of = env.get("CIG_AS_OF")
    s = Settings(
        llm_provider=env.get("CIG_LLM_PROVIDER", "mock").strip().lower(),
        llm_base_url=env.get("CIG_LLM_BASE_URL", Settings.llm_base_url).rstrip("/"),
        llm_model=env.get("CIG_LLM_MODEL", Settings.llm_model),
        llm_api_key=env.get("CIG_LLM_API_KEY", "") or (
            _key_from_file(env["CIG_LLM_API_KEY_FILE"], env.get("CIG_LLM_API_KEY_NAME", "CIG_LLM_API_KEY"))
            if env.get("CIG_LLM_API_KEY_FILE") else ""),
        llm_timeout_s=float(env.get("CIG_LLM_TIMEOUT_S", "600")),
        allow_remote_llm=env.get("CIG_ALLOW_REMOTE_LLM", "false").lower() == "true",
        claims_api_base=env.get("CIG_CLAIMS_API_BASE", Settings.claims_api_base).rstrip("/"),
        claims_api_token=env.get("CIG_CLAIMS_API_TOKEN", Settings.claims_api_token),
        extra_allowed_hosts=tuple(h.strip() for h in env.get("CIG_EXTRA_ALLOWED_HOSTS", "").split(",") if h.strip()),
        data_dir=Path(env.get("CIG_DATA_DIR", str(ROOT / "var"))),
        as_of=date.fromisoformat(as_of) if as_of else None,
    )
    if overrides:
        s = Settings(**{**s.__dict__, **overrides})
    return s
