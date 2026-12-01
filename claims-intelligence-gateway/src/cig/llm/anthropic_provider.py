"""Claude via the official Anthropic Python SDK (optional extra: `uv sync --extra anthropic`).

Structured output is requested with `output_config.format` (JSON schema). A server-side
refusal fallback is enabled, and a `refusal` stop reason is surfaced as a provider error so
the document goes to manual review instead of being processed with a partial answer.

Not exercised in CI: it needs an API key and sends documents off this machine, so the app
refuses to use it unless CIG_ALLOW_REMOTE_LLM=true.
"""

from __future__ import annotations

import os
import time
from typing import Any

from .base import LLMResult, ProviderError

DEFAULT_MODEL = "claude-opus-5-5"


class AnthropicProvider:
    name = "anthropic"
    is_live = True
    is_remote = True

    def __init__(self, api_key: str, model: str | None, http_client, max_tokens: int = 16000):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover - optional dependency
            raise ProviderError("install the optional extra: uv sync --extra anthropic") from e
        self._anthropic = anthropic
        self.model = model or DEFAULT_MODEL
        self.max_tokens = max_tokens
        # The SDK (2.x) takes an httpx2 client; ours carries the egress allowlist hook.
        self.client = anthropic.Anthropic(api_key=api_key, http_client=http_client, max_retries=2)

    def generate(self, system: str, user: str, schema: dict[str, Any]) -> LLMResult:
        t0 = time.monotonic()
        try:
            resp = self.client.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": os.environ.get("CIG_ANTHROPIC_EFFORT", "medium"),
                               "format": {"type": "json_schema", "schema": schema}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except self._anthropic.APIStatusError as e:
            raise ProviderError(f"HTTP {e.status_code}: {type(e).__name__}") from e
        except self._anthropic.APIConnectionError as e:
            raise ProviderError(f"connection error: {type(e).__name__}") from e
        except self._anthropic.APIError as e:
            raise ProviderError(f"API error: {type(e).__name__}: {str(e)[:200]}") from e
        latency = int((time.monotonic() - t0) * 1000)
        if resp.stop_reason == "refusal":
            raise ProviderError("model declined the request (refusal)")
        if resp.stop_reason == "max_tokens":
            raise ProviderError("output truncated at max_tokens")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return LLMResult(text=text, model=resp.model, latency_ms=latency, input_tokens=resp.usage.input_tokens,
                         output_tokens=resp.usage.output_tokens, meta={"stop_reason": resp.stop_reason})
