"""Local speech: faster-whisper (speech -> text) and Kokoro ONNX (text -> speech).

CPU only. Models live under var/models and are loaded lazily. Any failure is
raised as SpeechError so the caller can pause the interview and say so -
a failed recognition is never turned into an empty or negative answer.
"""
from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from importlib.metadata import version
from pathlib import Path

from ..settings import Settings

# Recogniser-reported thresholds. avg_logprob and no_speech_prob are Whisper's
# own numbers; they are not calibrated confidence scores and are only used to
# decide "ask again".
# -1.0 and 0.6 are Whisper's own default log-probability and no-speech thresholds.
UNCERTAIN_AVG_LOGPROB = float(os.environ.get("CLAIMS_LAB_STT_UNCERTAIN_LOGPROB", "-1.0"))
NO_SPEECH_PROB = 0.6
# Below this RMS level the upload is treated as silence and not sent to the recogniser,
# because Whisper invents short words ("You") when given digital silence.
SILENCE_RMS = 0.003
LOW_WORD_PROB = 0.5
LOW_WORD_SHARE = 0.34


class SpeechError(Exception):
    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


class DisabledSpeech:
    """Text-only mode: no recognition, no synthesis. The UI and API say so plainly."""
    enabled = False
    stt_name = tts_name = "disabled"

    def __init__(self, reason: str):
        self.reason = reason

    def transcribe(self, audio: bytes) -> dict:
        raise SpeechError("speech_to_text", self.reason)

    def synthesize(self, text: str, voice: str | None = None) -> dict:
        raise SpeechError("text_to_speech", self.reason)

    def tts_path(self, key: str) -> Path:
        return Path("/nonexistent")


def build_speech(settings: Settings):
    """Real engine when the speech extra and models are present, otherwise a clearly labelled disabled one."""
    if settings.speech == "off":
        return DisabledSpeech("speech is switched off (CLAIMS_LAB_SPEECH=off); this is the text-only demo")
    try:
        version("faster-whisper"), version("kokoro-onnx")
    except Exception:
        return DisabledSpeech("speech packages are not installed (run ./lab setup, or `uv sync --extra speech`)")
    if not (settings.models_dir / "kokoro" / "kokoro-v1.0.onnx").exists():
        return DisabledSpeech("speech models have not been downloaded (run ./lab setup)")
    return SpeechEngine(settings)


class SpeechEngine:
    enabled = True

    def __init__(self, settings: Settings):
        self.s = settings
        self._stt = None
        self._tts = None
        self._stt_lock = threading.Lock()
        self._tts_lock = threading.Lock()
        self.stt_name = f"faster-whisper {version('faster-whisper')} {settings.stt_model} int8 cpu"
        self.tts_name = f"kokoro-onnx {version('kokoro-onnx')} kokoro-v1.0"
        settings.tts_cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ speech to text
    def _load_stt(self):
        if self._stt is None:
            os.environ.setdefault("HF_HOME", str(self.s.models_dir / "hf"))
            from faster_whisper import WhisperModel
            self._stt = WhisperModel(self.s.stt_model, device="cpu", compute_type="int8",
                                     cpu_threads=self.s.stt_threads, download_root=str(self.s.models_dir / "hf"))
        return self._stt

    def transcribe(self, audio: bytes) -> dict:
        t0 = time.perf_counter()
        try:
            import numpy as np
            from faster_whisper.audio import decode_audio
            samples = decode_audio(io.BytesIO(audio), sampling_rate=16000)
            duration_ms = int(len(samples) / 16)
            rms = float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0
            if rms < SILENCE_RMS:
                return {"text": "", "engine": "faster-whisper", "model": self.stt_name, "avg_logprob": None,
                        "no_speech_prob": None, "uncertain": False, "low_probability_words": [], "silent": True,
                        "audio_duration_ms": duration_ms, "elapsed_ms": int((time.perf_counter() - t0) * 1000)}
            with self._stt_lock:
                model = self._load_stt()
                segments, info = model.transcribe(samples, language="en", beam_size=5, word_timestamps=True,
                                                  condition_on_previous_text=False, vad_filter=False)
                segments = list(segments)
        except Exception as e:  # decode errors, model errors - all surface as a speech failure
            stage = "audio_decode" if "av." in type(e).__module__ or "Invalid data" in str(e) else "speech_to_text"
            raise SpeechError(stage, f"{type(e).__name__}: {str(e)[:160]}") from e
        text = " ".join(s.text.strip() for s in segments).strip()
        words = [w for s in segments for w in (s.words or [])]
        low_words = [w.word.strip() for w in words if w.probability < LOW_WORD_PROB]
        avg = min((s.avg_logprob for s in segments), default=None)
        nsp = max((s.no_speech_prob for s in segments), default=None)
        uncertain = bool(text) and (avg < UNCERTAIN_AVG_LOGPROB or nsp > NO_SPEECH_PROB
                                    or len(low_words) / max(len(words), 1) > LOW_WORD_SHARE)
        return {"text": text, "engine": "faster-whisper", "model": self.stt_name,
                "avg_logprob": None if avg is None else round(avg, 3),
                "no_speech_prob": None if nsp is None else round(nsp, 3),
                "uncertain": uncertain, "low_probability_words": low_words, "silent": False,
                "audio_duration_ms": duration_ms, "elapsed_ms": int((time.perf_counter() - t0) * 1000)}

    # ------------------------------------------------------------ text to speech
    def _load_tts(self):
        if self._tts is None:
            from kokoro_onnx import Kokoro
            d = self.s.models_dir / "kokoro"
            self._tts = Kokoro(str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin"))
        return self._tts

    def tts_path(self, key: str) -> Path:
        return self.s.tts_cache_dir / f"{key}.wav"

    def synthesize(self, text: str, voice: str | None = None) -> dict:
        """Synthesise a system prompt to a cached WAV file and return a reference to it."""
        import soundfile as sf
        voice = voice or self.s.tts_voice
        key = hashlib.sha256(f"{self.tts_name}|{voice}|{text}".encode()).hexdigest()[:32]
        path = self.tts_path(key)
        t0 = time.perf_counter()
        cached = path.exists()
        try:
            if not cached:
                with self._tts_lock:
                    samples, rate = self._load_tts().create(text, voice=voice, speed=1.0, lang="en-us")
                tmp = path.with_suffix(".tmp.wav")
                sf.write(tmp, samples, rate, subtype="PCM_16")
                tmp.replace(path)
            info = sf.info(path)
        except Exception as e:
            raise SpeechError("text_to_speech", f"{type(e).__name__}: {str(e)[:160]}") from e
        return {"kind": "synthesized_prompt", "url": f"/api/v1/voice/tts/{key}.wav",
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "duration_ms": int(info.duration * 1000),
                "media_type": "audio/wav", "engine": self.tts_name, "voice": voice,
                "_elapsed_ms": int((time.perf_counter() - t0) * 1000), "_cached": cached}
