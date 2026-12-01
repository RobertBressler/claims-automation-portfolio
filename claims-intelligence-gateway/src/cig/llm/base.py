"""Provider interface. Swapping providers never changes the pipeline or the validators."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(RuntimeError):
    """The provider could not produce a response (network, HTTP error, refusal, timeout)."""


@dataclass
class LLMResult:
    text: str
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str          # "mock", "openai_compatible", "anthropic"
    model: str
    is_live: bool      # True only when a real language model generates the output
    is_remote: bool    # True when documents leave this machine

    def generate(self, system: str, user: str, schema: dict[str, Any]) -> LLMResult: ...
