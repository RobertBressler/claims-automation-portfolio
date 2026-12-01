"""Write JSON Schema, OpenAPI documents and worked examples from the live models.

Schemas come straight from the Pydantic models; the example request/response
pairs are produced by running real requests through the application (with a
stub speech engine), so they cannot drift from actual behaviour.
Usage: ./lab schemas
"""
import json
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))


def write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def build() -> dict[str, object]:
    from claims_lab.app import create_app
    from claims_lab.contract.models import CONTRACT_MODELS
    from claims_lab.settings import Settings
    from claims_lab.sims.app import Fnol, create_sim_app
    from claims_lab.workbench.intake import CARRIER_FORMATS
    from conftest import FakeSpeech

    out: dict[str, object] = {}
    for m in CONTRACT_MODELS:
        out[f"schemas/{m.__name__}.schema.json"] = m.model_json_schema()
    for fmt, (model, _, desc) in CARRIER_FORMATS.items():
        out[f"schemas/simulated/{fmt}.schema.json"] = {"description": desc, **model.model_json_schema()}
    out["schemas/simulated/claims-system-fnol-v1.schema.json"] = {
        "description": "SIMULATED receiving API requirements (minimum the simulator validates)", **Fnol.model_json_schema()}

    tmp = Path(tempfile.mkdtemp())
    settings = Settings(data_dir=tmp, sim_base_url="http://127.0.0.1:9")      # simulator deliberately unreachable here
    settings.background_workers = False
    settings.policy_timeout_s = 0.2
    app = create_app(settings, speech=FakeSpeech())
    out["schemas/openapi.json"] = app.openapi()
    out["schemas/openapi.simulators.json"] = create_sim_app(tmp / "sim.sqlite3").openapi()

    # worked examples: real requests through the real engine, with stable ids
    with TestClient(app) as c:
        sid = c.post("/api/v1/interview/sessions", json={"claimant_name": "Dana Sample", "acknowledge_synthetic": True}).json()["session_id"]
        fix = lambda o: json.loads(json.dumps(o).replace(sid, "SES-EXAMPLE0001"))

        def event(n, etype, text, **payload):
            env = {"schema_version": "1.0", "event_id": f"evt-example-{n:04d}", "session_id": sid, "event_type": etype,
                   "turn_seq": n, "occurred_at": f"2026-11-30T15:00:{n:02d}Z",
                   "source": {"component": "voice-gateway", "version": "0.1.0",
                              "stt_model": "faster-whisper small.en int8 cpu", "interpreter": "deterministic-patterns 1"},
                   "payload": {"question_id": payload.pop("question_id", None),
                               "transcript": {"text": text, "input_mode": "microphone",
                                              "stt": {"engine": "faster-whisper", "model": "faster-whisper small.en int8 cpu",
                                                      "avg_logprob": -0.21, "no_speech_prob": 0.01, "uncertain": False,
                                                      "low_probability_words": []},
                                              "audio_ref": {"kind": "caller_audio_not_retained", "sha256": "0" * 64,
                                                            "duration_ms": 2100, "media_type": "audio/webm"}}, **payload}}
            r = c.post("/api/v1/interview/events", json=env)
            assert r.status_code == 200, r.text
            res = json.loads(json.dumps(r.json()))
            res["claim_id"] = "CLM-EXAMPLE0001"
            if res.get("handoff"):
                res["handoff"]["handoff_id"] = "HO-EXAMPLE0001"
            return fix(env), fix(res)

        ev = lambda q: [{"kind": "transcript", "ref": "SES-EXAMPLE0001#turn", "quote": q}]
        out["examples/01_caller_control.request.json"], out["examples/01_caller_control.response.json"] = event(
            1, "caller_control", "Yes.", question_id="consent", control="yes")
        out["examples/02_work_status_updated.request.json"], out["examples/02_work_status_updated.response.json"] = event(
            2, "work_status_updated", "No, I have not missed any work.", question_id="missed_work",
            answers=[{"field": "missed_work", "state": "known", "value": False, "certainty": "stated",
                      "evidence": ev("i have not missed any work")}])
        out["examples/03_confirmation.request.json"], out["examples/03_confirmation.response.json"] = event(
            3, "caller_control", "Yes, that's right.", question_id="missed_work", control="yes")
        out["examples/04_work_status_updated_escalates.request.json"], out["examples/04_work_status_updated_escalates.response.json"] = event(
            4, "work_status_updated", "Actually I am using vacation days this week.", question_id="reduced_hours",
            answers=[{"field": "paid_leave_used", "state": "known", "value": True, "certainty": "stated",
                      "evidence": ev("i am using vacation days this week")}])
    for name in ("carrier_a/routine_back_strain", "carrier_b/conflicting_date_same_worker"):
        out[f"examples/intake_{name.replace('/', '_')}.request.json"] = json.loads((ROOT / "fixtures" / f"{name}.json").read_text())
    out["examples/intake_form.request.json"] = {"claimant_name": "Lee Example", "employer_name": "Pinecrest Bakery Supply",
                                                "date_of_injury": "2026-11-10", "incident_description": "Slipped on a wet floor near the ovens",
                                                "body_part": "right knee", "treatment_received": "yes", "missed_work": "unknown", "restrictions": "no"}
    return out


if __name__ == "__main__":
    files = build()
    for rel, obj in files.items():
        write(ROOT / rel, obj)
    print(f"wrote {len(files)} files under schemas/ and examples/")
