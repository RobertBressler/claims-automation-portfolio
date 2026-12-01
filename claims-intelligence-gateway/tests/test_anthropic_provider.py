"""Anthropic provider against the real SDK with a stubbed transport (no network, no key)."""

import json

import pytest

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx2")

from cig.llm.anthropic_provider import AnthropicProvider  # noqa: E402
from cig.llm.base import ProviderError  # noqa: E402
from cig.security.egress import guarded_client  # noqa: E402


def make(handler):
    http = guarded_client(frozenset({"api.anthropic.com"}), transport=httpx.MockTransport(handler), lib=httpx)
    return AnthropicProvider("test-key-not-real", None, http)


def reply(text="{}", stop="end_turn"):
    return httpx.Response(200, json={"id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                                     "content": [{"type": "text", "text": text}], "stop_reason": stop,
                                     "stop_sequence": None, "usage": {"input_tokens": 12, "output_tokens": 3}})


def test_request_uses_structured_output_and_fallbacks():
    seen = {}

    def handler(req):
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return reply('{"ok": true}')
    res = make(handler).generate("system text", "user text", {"type": "object"})
    body = seen["body"]
    assert seen["url"].startswith("https://api.anthropic.com/v1/messages")
    assert body["model"] == "claude-opus-5-5" and body["system"] == "system text"
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}
    assert body["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in seen["headers"]["anthropic-beta"]
    assert res.text == '{"ok": true}' and res.output_tokens == 3


def test_refusal_becomes_provider_error():
    with pytest.raises(ProviderError, match="refusal"):
        make(lambda req: reply("", "refusal")).generate("s", "u", {})


def test_http_error_becomes_provider_error():
    with pytest.raises(ProviderError, match="HTTP 400"):
        make(lambda req: httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error",
                                                                                 "message": "bad"}})).generate("s", "u", {})


def test_egress_guard_applies_to_the_sdk_client():
    http = guarded_client(frozenset({"127.0.0.1:1"}), transport=httpx.MockTransport(lambda r: reply()), lib=httpx)
    p = AnthropicProvider("test-key-not-real", None, http)
    with pytest.raises(ProviderError):
        p.generate("s", "u", {})
