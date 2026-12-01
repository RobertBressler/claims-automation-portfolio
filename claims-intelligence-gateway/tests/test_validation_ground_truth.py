"""Validators run on the *correct* extraction must raise exactly the exceptions each synthetic
document was designed to contain. This separates validator correctness from model accuracy."""

import json

import pytest
from conftest import AS_OF, ROOT

from cig.db import connect
from cig.models import FieldResult, LineItem, NormalizedExtraction
from cig.pipeline import content_hash
from cig.retrieval import search as R
from cig.simulator.app import SEED_CLAIMS
from cig.validation import rules

PIPELINE_ONLY = {"PROMPT_INJECTION_SUSPECTED", "UNREADABLE_DOCUMENT"}
CLAIMS = {c["claim_number"]: c for c in SEED_CLAIMS}


def truth_extraction(t: dict) -> NormalizedExtraction:
    ex = NormalizedExtraction(document_type=t["document_type"])
    for k, v in t.items():
        if k in ("document_type", "line_items", "wage_period_amounts", "missing_information"):
            continue
        ex.fields[k] = FieldResult(name=k, value=v, status="supported" if v is not None else "absent")
    ex.line_items = [LineItem(**li) for li in t["line_items"]]
    ex.wage_period_amounts = [FieldResult(name=f"p{i}", value=a, status="supported") for i, a in enumerate(t["wage_period_amounts"])]
    return ex


def find_by_name(name):
    hits = [c for c in SEED_CLAIMS if name and set(name.lower().replace(".", "").split()) >= set(c["claimant_name"].lower().replace(".", "").split()) - {"r"}]
    return hits[0] if len(hits) == 1 else None


def cases(truth_dir="ground_truth"):
    manifest = json.loads((ROOT / "data" / "manifest.json").read_text())
    prior, out = [], []
    for e in manifest:
        t = json.loads((ROOT / "data" / truth_dir / f"{e['doc_id']}.json").read_text())
        text = (ROOT / "data" / "documents" / f"{e['doc_id']}.txt").read_text()
        out.append((e, t, text, list(prior)))
        prior.append(rules.PriorDocument(e["doc_id"], content_hash(text), t["document_type"], t["provider_npi"],
                                         t["provider_name"], t["invoice_number"]))
    return out


@pytest.fixture(scope="module")
def conn():
    c = connect(":memory:")
    R.index(c)
    return c


@pytest.mark.parametrize("entry,truth,text,prior", cases() + cases("ground_truth_v2"), ids=lambda x: x["doc_id"] if isinstance(x, dict) and "doc_id" in x else "")
def test_validators_raise_designed_exceptions(entry, truth, text, prior, conn):
    if "UNREADABLE_DOCUMENT" in entry["expected_exceptions"]:
        pytest.skip("handled before validation (see test_pipeline)")
    claim = CLAIMS.get(truth["claim_number"])
    ctx = rules.Context(entry["doc_id"], content_hash(text), claim, None if claim else find_by_name(truth["claimant_name"]),
                        prior, AS_OF)
    got = {i.code for i in rules.validate(truth_extraction(truth), ctx, conn)}
    assert got == set(entry["expected_exceptions"]) - PIPELINE_ONLY


def test_every_issue_carries_a_retrieved_citation(conn):
    expected = {"DUPLICATE_INVOICE": "CHM-4.1", "FEE_SCHEDULE_EXCEEDED": "CHM-4.2", "BILL_TOTAL_MISMATCH": "CHM-4.3",
                "INVALID_NPI": "CHM-4.4", "WAGE_PERIOD_SUM_MISMATCH": "CHM-5.1", "DATE_OF_INJURY_CONFLICT": "CHM-3.1",
                "DATE_IN_FUTURE": "CHM-3.2", "SSN_MISMATCH": "CHM-2.2", "CLAIM_NUMBER_UNKNOWN": "CHM-2.1",
                "PROMPT_INJECTION_SUSPECTED": "CHM-8.1", "MISSING_REQUIRED_FIELD": "CHM-7.1"}
    for code, section in expected.items():
        hit = R.search(conn, rules.CITATION_QUERY[code], 1)
        assert hit and hit[0].section_id == section, code


def test_readability():
    assert rules.readability_issue("") is not None
    assert rules.readability_issue("\x00� garbage " * 10) is not None
    assert rules.readability_issue("WORK STATUS REPORT\nPatient: Test Person\nWork Status: FULL DUTY\n") is None
