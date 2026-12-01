"""Any server that implements the OpenAI-style /chat/completions API with JSON-schema output.

Verified with a local llama.cpp server (CPU). The same code works with vLLM, Ollama's
OpenAI endpoint, or a hosted OpenAI-compatible service if the operator allows remote use.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..security.egress import EgressBlocked
from .base import LLMResult, ProviderError

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "host.docker.internal"}  # the last = Docker host from a container


class OpenAICompatibleProvider:
    name = "openai_compatible"
    is_live = True

    RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

    def __init__(self, base_url: str, model: str, client: httpx.Client, api_key: str = "", max_tokens: int = 1800,
                 retries: int = 1, backoff_s: float = 2.0, sleep: Callable[[float], None] = time.sleep):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.client = client
        self.api_key = api_key
        self.max_tokens = max_tokens
        self.is_remote = urlsplit(self.base_url).hostname not in LOCAL_HOSTS
        self.retries, self.backoff_s, self._sleep = retries, backoff_s, sleep

    def generate(self, system: str, user: str, schema: dict[str, Any]) -> LLMResult:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "claim_document_extraction", "strict": True, "schema": schema}},
        }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        t0 = time.monotonic()
        for attempt in range(self.retries + 1):
            last = attempt == self.retries
            try:
                r = self.client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if last:
                    raise ProviderError(f"{type(e).__name__} after {attempt + 1} attempt(s)") from e
                self._sleep(self.backoff_s * (attempt + 1))
                continue
            except EgressBlocked as e:  # policy refusal - never retried
                raise ProviderError(f"EgressBlocked: {e}") from e
            except httpx.HTTPError as e:
                raise ProviderError(f"{type(e).__name__}: {e}") from e
            if r.status_code in self.RETRY_STATUS and not last:
                self._sleep(self.backoff_s * (attempt + 1))
                continue
            break
        latency = int((time.monotonic() - t0) * 1000)
        if r.status_code != 200:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(f"unexpected response shape: {str(data)[:300]}") from e
        if choice.get("finish_reason") == "length":
            raise ProviderError(f"output truncated at max_tokens={self.max_tokens}; not retried")
        usage = data.get("usage") or {}
        return LLMResult(text=text, model=data.get("model") or self.model, latency_ms=latency,
                         input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                         meta={"finish_reason": choice.get("finish_reason")})
