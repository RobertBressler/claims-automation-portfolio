"""Shared fixtures. The simulated external systems run as a real HTTP server in a
background thread so timeouts, lost responses and retries are exercised for real."""
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from claims_lab.app import create_app
from claims_lab.interview.speech import SpeechError
from claims_lab.settings import Settings
from claims_lab.sims.app import create_sim_app

ROOT = Path(__file__).resolve().parents[1]


class FakeSpeech:
    """Stands in for Whisper/Kokoro in the fast suite. Real speech is covered by `-m audio`."""
    tts_name, stt_name = "fake-tts", "fake-stt"

    def __init__(self):
        self.next_transcript = None      # dict, or an Exception to raise
        self.tts_fails = False

    def synthesize(self, text, voice=None):
        if self.tts_fails:
            raise SpeechError("text_to_speech", "synthesiser unavailable")
        return {"kind": "synthesized_prompt", "url": "/api/v1/voice/tts/fake.wav", "sha256": "0" * 64, "duration_ms": 1000,
                "media_type": "audio/wav", "engine": self.tts_name, "voice": "fake", "_elapsed_ms": 0, "_cached": True}

    def transcribe(self, audio):
        if isinstance(self.next_transcript, Exception):
            raise self.next_transcript
        base = {"engine": "fake", "model": self.stt_name, "avg_logprob": -0.2, "no_speech_prob": 0.01, "uncertain": False,
                "low_probability_words": [], "audio_duration_ms": 1000, "elapsed_ms": 1}
        return {**base, **(self.next_transcript or {"text": audio.decode()})}

    def tts_path(self, key):
        return Path("/nonexistent")


@pytest.fixture(scope="session")
def sim_server(tmp_path_factory):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    app = create_sim_app(tmp_path_factory.mktemp("sim") / "sim.sqlite3")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(base + "/sim/health", timeout=0.5)
            break
        except httpx.HTTPError:
            time.sleep(0.05)
    yield base
    server.should_exit = True


class Sim:
    def __init__(self, base):
        self.base = base

    def set(self, **kw):
        httpx.post(self.base + "/sim/control", json={"hang_seconds": 1.2, **kw}).raise_for_status()

    def received(self, claim_id=None):
        recs = httpx.get(self.base + "/sim/claims-system/v1/fnol").json()["records"]
        return [r for r in recs if claim_id is None or r["body"]["externalRef"] == claim_id]


@pytest.fixture
def sim(sim_server):
    s = Sim(sim_server)
    s.set()
    yield s
    s.set()


@pytest.fixture
def settings(tmp_path, sim_server):
    s = Settings(data_dir=tmp_path, sim_base_url=sim_server)
    s.background_workers = False
    s.delivery_timeout_s, s.policy_timeout_s = 0.5, 0.5
    s.delivery_backoff_s = (0.0,)
    s.delivery_max_attempts = 3
    return s


@pytest.fixture
def speech():
    return FakeSpeech()


@pytest.fixture
def client(settings, speech, sim):
    with TestClient(create_app(settings, speech=speech)) as c:
        yield c


def login(client, reviewer="r.alvarez", pin="demo-1234"):
    r = client.post("/api/v1/auth/login", json={"reviewer_id": reviewer, "demo_pin": pin})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture
def auth(client):
    return login(client)


CARRIER_A = {"formatVersion": "A1", "claimRef": "NM-2026-000123", "rcvdTs": "11/04/2026 09:15",
             "empName": "Harborview Logistics", "polNo": "WC-SIM-10021", "state": "FL", "wkrFirst": "Dana", "wkrLast": "Sample",
             "doi": "11/03/2026", "dor": "11/03/2026", "accDesc": "Lifting a box of parts, felt a pull in the lower back",
             "bodyPart": "lower back", "lostTimeInd": "N", "rtwRestrInd": "U", "txInd": "Y", "txType": "CLINIC"}
CARRIER_B = {"schema": "harbor.fnol/2", "meta": {"submissionId": "HT-88412", "submittedAt": "2026-11-05T14:15:00Z"},
             "employer": {"legalName": "Harborview Logistics", "policy": {"number": "WC-SIM-10021"}, "jurisdiction": "FL"},
             "employee": {"fullName": "Sample, Dana"},
             "injury": {"occurred": {"year": 2026, "month": 11, "day": 4}, "reportedToEmployer": "2026-11-04",
                        "narrative": "Strained lower back moving stock", "bodyParts": ["lower back"], "description": "strain"},
             "treatment": {"received": True, "setting": "urgent_care"},
             "work": {"lostTime": "unknown", "restrictions": {"present": None, "notes": ""}, "reducedSchedule": False}}


class Interview:
    """Drives an interview through the text endpoint (same engine path as audio)."""

    def __init__(self, client):
        self.c = client
        r = client.post("/api/v1/interview/sessions", json={"claimant_name": "Dana Sample", "acknowledge_synthetic": True})
        assert r.status_code == 200, r.text
        self.sid, self.claim_id = r.json()["session_id"], r.json()["claim_id"]
        self.last = None

    def say(self, text):
        r = self.c.post(f"/api/v1/interview/sessions/{self.sid}/text", json={"text": text})
        assert r.status_code == 200, r.text
        self.last = r.json()
        return self.last["result"]

    def run(self, *lines):
        for line in lines:
            out = self.say(line)
        return out

    def view(self):
        return self.c.get(f"/api/v1/interview/sessions/{self.sid}").json()

    def field(self, auth, name):
        d = self.c.get(f"/api/v1/claims/{self.claim_id}", headers=auth).json()
        return next(f for f in d["fields"] if f["field"] == name)


@pytest.fixture
def interview(client):
    return Interview(client)


ROUTINE = ["yes", "No, I have not missed any work", "yes that's right", "no", "No, I have no restrictions", "yes",
           "I work for Harborview Logistics", "yes", "It was November 3rd, 2026", "yes",
           "I was lifting a box of parts and felt a pull in my lower back", "my lower back",
           "Yes, I went to an urgent care clinic", "No, nothing else"]
