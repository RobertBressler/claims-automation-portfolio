"""Call the provider, parse and schema-validate the reply, retry once with the error, fail closed."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from ..llm.base import LLMProvider, ProviderError
from ..models import ModelExtraction, extraction_json_schema
from .prompt import SYSTEM_PROMPT, build_repair_message, build_user_message

MAX_ATTEMPTS = 2
SCHEMA = extraction_json_schema()


@dataclass
class Attempt:
    number: int
    ok: bool
    error: str | None
    latency_ms: int
    model: str | None
    raw: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class ExtractionOutcome:
    extraction: ModelExtraction | None
    attempts: list[Attempt] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.extraction is not None


def _strip_fences(text: str) -> str:
    t = text.strip()
    m = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", t, re.S)
    return m.group(1) if m else t


def parse_reply(text: str) -> ModelExtraction:
    """Strict parse. Raises ValueError with a short, model-readable message."""
    try:
        data: Any = json.loads(_strip_fences(text))
    except json.JSONDecodeError as e:
        raise ValueError(f"reply is not valid JSON ({e.msg} at position {e.pos})") from e
    if not isinstance(data, dict):
        raise ValueError("reply must be a JSON object")
    try:
        return ModelExtraction.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:8])
        raise ValueError(f"reply does not match the schema: {problems}") from e


def extract(provider: LLMProvider, doc_id: str, text: str) -> ExtractionOutcome:
    user = build_user_message(doc_id, text)
    outcome = ExtractionOutcome(extraction=None)
    message = user
    for n in range(1, MAX_ATTEMPTS + 1):
        try:
            res = provider.generate(SYSTEM_PROMPT, message, SCHEMA)
        except ProviderError as e:
            outcome.attempts.append(Attempt(n, False, f"provider error: {e}", 0, None, ""))
            outcome.error = f"provider error: {e}"
            return outcome  # transport failures are not retried here; the document is re-queued by the operator
        try:
            outcome.extraction = parse_reply(res.text)
            outcome.attempts.append(Attempt(n, True, None, res.latency_ms, res.model, res.text[:20000],
                                            res.input_tokens, res.output_tokens))
            return outcome
        except ValueError as e:
            outcome.attempts.append(Attempt(n, False, str(e), res.latency_ms, res.model, res.text[:20000],
                                            res.input_tokens, res.output_tokens))
            outcome.error = str(e)
            message = build_repair_message(user, str(e))
    return outcome
