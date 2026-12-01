"""The published contract (JSON Schema, OpenAPI, examples) matches the code."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(scope="module")
def built():
    import export_schemas
    return export_schemas.build()


def test_committed_schemas_and_examples_are_current(built):
    stale = [rel for rel, obj in built.items()
             if not (ROOT / rel).exists() or json.loads((ROOT / rel).read_text()) != json.loads(json.dumps(obj))]
    assert not stale, f"run ./lab schemas - out of date: {stale}"


def test_contract_is_versioned_and_documented(built):
    env = built["schemas/EventEnvelope.schema.json"]
    assert env["properties"]["schema_version"]["const"] == "1.0"
    assert {"event_id", "session_id", "event_type", "turn_seq", "occurred_at", "source", "payload"} <= set(env["required"])
    api = built["schemas/openapi.json"]
    for path in ("/api/v1/interview/events", "/api/v1/intake/form", "/api/v1/intake/carrier/{format_id}",
                 "/api/v1/claims/{claim_id}/approve", "/api/v1/claims/{claim_id}/submit",
                 "/api/v1/staff/escalations/{escalation_id}/disposition"):
        assert path in api["paths"], path
    sim = built["schemas/openapi.simulators.json"]
    assert "SIMULATED" in sim["info"]["title"] and "/sim/claims-system/v1/fnol" in sim["paths"]


def test_examples_validate_against_the_models(built):
    from claims_lab.contract.models import EventEnvelope, EventResult, FormReport
    from claims_lab.workbench.intake import CarrierA, CarrierB
    n = 0
    for rel, obj in built.items():
        if not rel.startswith("examples/"):
            continue
        n += 1
        if "intake_carrier_a" in rel:
            CarrierA.model_validate(obj)
        elif "intake_carrier_b" in rel:
            CarrierB.model_validate(obj)
        elif "intake_form" in rel:
            FormReport.model_validate(obj)
        elif rel.endswith(".request.json"):
            EventEnvelope.model_validate(obj)
        else:
            EventResult.model_validate(obj)
    assert n >= 10


def test_example_shows_escalation_and_next_action(built):
    res = built["examples/04_work_status_updated_escalates.response.json"]
    assert res["next_action"]["action"] == "request_human_handoff" and res["routing"]["route"] == "human_review"
    assert res["routing"]["signals"][0]["reason_code"] == "ABSENCE_WITH_CONTINUED_PAY" and res["handoff"]["status"] == "waiting"
    ok = built["examples/02_work_status_updated.response.json"]
    assert ok["next_action"]["action"] == "confirm_answer" and ok["routing"]["route"] == "potentially_medical_only_pending_review"


def test_claim_json_never_contains_audio(built):
    blob = json.dumps(built)
    assert "base64" not in blob and "data:audio" not in blob


def test_fixture_payloads_are_valid_for_their_simulated_formats():
    from claims_lab.workbench.intake import CarrierA, CarrierB
    for p in (ROOT / "fixtures" / "carrier_a").glob("*.json"):
        CarrierA.model_validate(json.loads(p.read_text()))
    for p in (ROOT / "fixtures" / "carrier_b").glob("*.json"):
        CarrierB.model_validate(json.loads(p.read_text()))
