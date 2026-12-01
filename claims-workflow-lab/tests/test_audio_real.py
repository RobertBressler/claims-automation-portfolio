"""Real speech models (CPU). Not part of the fast suite: run with ./lab test-audio."""
import re
from pathlib import Path

import pytest
import yaml

from claims_lab.interview import flow
from claims_lab.interview.speech import SpeechEngine, SpeechError
from claims_lab.settings import Settings

pytestmark = pytest.mark.audio
ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "fixtures" / "audio"
words = lambda s: re.findall(r"[a-z0-9']+", s.lower())


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    if not (ROOT / "var/models/kokoro/kokoro-v1.0.onnx").exists():
        pytest.skip("speech models not installed - run ./lab setup")
    return SpeechEngine(Settings(data_dir=tmp_path_factory.mktemp("speech")))


def test_every_fixture_file_exists():
    for u in yaml.safe_load((AUDIO / "utterances.yaml").read_text())["utterances"]:
        assert (AUDIO / f"{u['id']}.ogg").stat().st_size > 500, u["id"]


@pytest.mark.parametrize("fid,expected", [
    ("no_missed_work", "No, I have not missed any work."),
    ("vacation_days", "I have not missed work because I am using vacation days."),
    ("checking_concussion", "They are checking me for a concussion."),
    ("cant_breathe", "I can't breathe very well right now."),
    ("real_person", "Can I talk to a real person, please?"),
])
def test_real_transcription_of_synthetic_recordings(engine, fid, expected):
    out = engine.transcribe((AUDIO / f"{fid}.ogg").read_bytes())
    assert words(out["text"]) == words(expected)
    assert out["uncertain"] is False and out["avg_logprob"] is not None


def test_noise_is_flagged_uncertain_and_silence_is_not_transcribed(engine):
    noisy = engine.transcribe((AUDIO / "noisy_answer.ogg").read_bytes())
    assert noisy["uncertain"] is True
    quiet = engine.transcribe((AUDIO / "silence.ogg").read_bytes())
    assert quiet["text"] == "" and quiet["silent"] is True


def test_undecodable_audio_raises_a_speech_error(engine):
    with pytest.raises(SpeechError) as e:
        engine.transcribe(b"this is not an audio file")
    assert e.value.stage == "audio_decode"


def test_synthesised_prompt_is_real_audio_that_transcribes_back(engine):
    q = flow.BY_ID["missed_work"]
    ref = engine.synthesize(q.prompt)
    path = engine.tts_path(ref["url"].split("/")[-1].removesuffix(".wav"))
    assert ref["duration_ms"] > 3000 and path.read_bytes()[:4] == b"RIFF"
    heard = words(engine.transcribe(path.read_bytes())["text"])
    said = words(q.prompt)
    overlap = len(set(heard) & set(said)) / len(set(said))
    assert overlap > 0.85, heard                      # the generated speech is intelligible to the recogniser
    again = engine.synthesize(q.prompt)
    assert again["_cached"] is True and again["sha256"] == ref["sha256"]
