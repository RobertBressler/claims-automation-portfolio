"""Live-model test. Skipped unless CIG_LIVE_TESTS=1 and a real provider is configured (./cig test-live)."""

import json
import os

import pytest
from conftest import ROOT

from cig.config import load_settings
from cig.extraction import evidence, extractor
from cig.llm.factory import build_provider

pytestmark = pytest.mark.live


@pytest.mark.skipif(os.environ.get("CIG_LIVE_TESTS") != "1", reason="set CIG_LIVE_TESTS=1")
def test_live_model_returns_schema_valid_evidenced_output():
    settings = load_settings()
    provider = build_provider(settings)
    assert provider.is_live, "configure CIG_LLM_PROVIDER=openai_compatible or anthropic"
    text = (ROOT / "data" / "documents" / "c1-wage.txt").read_text()
    out = extractor.extract(provider, "c1-wage", text)
    assert out.ok, out.error
    ex = evidence.verify(out.extraction, text)
    truth = json.loads((ROOT / "data" / "ground_truth" / "c1-wage.json").read_text())
    assert ex.document_type == "wage_statement"
    assert ex.value("claim_number") == truth["claim_number"]
    assert ex.value("average_weekly_wage") == truth["average_weekly_wage"]
