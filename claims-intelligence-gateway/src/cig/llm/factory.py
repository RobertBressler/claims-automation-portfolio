"""Build the configured provider. Refuses remote providers unless explicitly allowed."""

from __future__ import annotations

from ..config import Settings
from ..security.egress import guarded_client
from .base import LLMProvider, ProviderError
from .mock import MockProvider
from .openai_compatible import OpenAICompatibleProvider


def build_provider(settings: Settings, on_block=None) -> LLMProvider:
    kind = settings.llm_provider
    if kind == "mock":
        return MockProvider()
    if kind == "openai_compatible":
        client = guarded_client(settings.allowed_hosts, timeout=settings.llm_timeout_s, on_block=on_block)
        p = OpenAICompatibleProvider(settings.llm_base_url, settings.llm_model, client, settings.llm_api_key)
    elif kind == "anthropic":
        from .anthropic_provider import AnthropicProvider
        if not settings.llm_api_key:
            raise ProviderError("CIG_LLM_API_KEY is required for the anthropic provider")
        try:
            import httpx2
        except ImportError as e:
            raise ProviderError("install the optional extra: uv sync --extra anthropic") from e
        client = guarded_client(settings.allowed_hosts, timeout=settings.llm_timeout_s, on_block=on_block, lib=httpx2)
        p = AnthropicProvider(settings.llm_api_key, settings.llm_model if settings.llm_model.startswith("claude") else None,
                              client)
    else:
        raise ProviderError(f"unknown provider {kind!r} (expected mock, openai_compatible or anthropic)")
    if p.is_remote and not settings.allow_remote_llm:
        raise ProviderError(f"{kind} endpoint is remote; set CIG_ALLOW_REMOTE_LLM=true to send documents off this machine")
    return p
