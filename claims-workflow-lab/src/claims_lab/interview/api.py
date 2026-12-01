"""Workflow B HTTP API.

Three groups of endpoints:
  * /interview/events        - the shared contract: validated events in, next action out
  * /interview/sessions/...  - the voice gateway: audio or text in, runs STT + interpretation,
                               builds a contract event and feeds it to the same engine
  * /staff/...               - the staff side of a human handoff
"""
from __future__ import annotations

import hashlib
import time
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import __version__
from ..contract.models import Disposition, EventEnvelope, EventResult
from ..db import audit, now_iso, row, rows
from ..workbench.api import reviewer
from ..workbench.claims import Conflict, NotFound, field_views
from . import engine, handoff
from .interpret import INTERPRETER_VERSION, interpret
from .speech import SpeechError

router = APIRouter(prefix="/api/v1")
MAX_AUDIO_BYTES = 8 * 1024 * 1024


class StartSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claimant_name: str | None = Field(None, description="Fictional name for the demo caller", max_length=80)
    retain_audio: bool = Field(False, description="Keep synthetic test recordings under var/recordings. Off by default.")
    acknowledge_synthetic: bool = Field(description="Caller confirms this is a demo and no real data will be used")


class TextTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=2000)
    interrupted_prompt: bool = False


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)


class Note(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=3)


def _attach_audio(request: Request, action: dict, timings: dict | None = None) -> dict:
    """Add a reference to synthesised speech for the prompt. A TTS failure is reported, not hidden."""
    speech = request.app.state.speech
    if not getattr(speech, "enabled", True):          # text-only demo: prompts are shown, not spoken
        return {**action, "audio_ref": None}
    try:
        ref = speech.synthesize(action["prompt_text"])
        if timings is not None:
            timings["tts_ms"], timings["tts_cached"] = ref.pop("_elapsed_ms"), ref.pop("_cached")
        ref = {k: v for k, v in ref.items() if not k.startswith("_")}
        return {**action, "audio_ref": ref}
    except SpeechError as e:
        if timings is not None:
            timings["tts_error"] = str(e)
        return {**action, "audio_ref": None, "tts_error": str(e)}


# ------------------------------------------------------------ contract endpoint
@router.post("/interview/events", tags=["interview contract"], response_model=EventResult,
             summary="Submit one interview event; returns routing and the next action")
def post_event(env: EventEnvelope, request: Request):
    st = request.app.state
    with st.db.tx() as c:
        return engine.process_event(c, st.rules, env)


# ------------------------------------------------------------ voice gateway
@router.post("/interview/sessions", tags=["voice gateway"])
def start(body: StartSession, request: Request):
    if not body.acknowledge_synthetic:
        raise HTTPException(422, "This demo only accepts synthetic data. Tick the acknowledgement to start.")
    with request.app.state.db.tx() as c:
        out = engine.start_session(c, body.claimant_name, body.retain_audio)
    out["next_action"] = _attach_audio(request, out["next_action"])
    return out


def _turn(request: Request, session_id: str, *, text: str | None = None, stt: dict | None = None,
          input_mode: str = "text_fallback", audio_ref: dict | None = None, failure: dict | None = None,
          interrupted: bool = False, timings: dict | None = None) -> dict:
    st = request.app.state
    timings = timings if timings is not None else {}
    with st.db.read() as c:
        s = row(c, "SELECT * FROM sessions WHERE id=?", session_id)
    if not s:
        raise NotFound(f"session {session_id} not found")
    import json
    last = json.loads(s["last_action_json"])
    seq = s["last_seq"] + 1
    ref = f"{session_id}#turn-{seq}"
    # While nothing is being asked (paused, emergency, ended) a bare "yes" or "no" answers no question.
    asking = last.get("expects") != "none"
    payload: dict = {"question_id": (last.get("question_id") or s["question_id"]) if asking else None,
                     "interrupted_prompt": interrupted}
    t0 = time.perf_counter()
    if failure:
        event_type, payload["failure"] = "speech_failed", failure
    elif not (text or "").strip():
        event_type = "silence_detected"
    else:
        sttinfo = None
        if stt:
            sttinfo = {k: stt[k] for k in ("engine", "model", "avg_logprob", "no_speech_prob", "uncertain", "low_probability_words")}
        payload["transcript"] = {"text": text.strip(), "input_mode": input_mode, "stt": sttinfo, "audio_ref": audio_ref}
        if stt and stt["uncertain"]:
            event_type = "utterance_captured"       # heard something, but not well enough to interpret
        else:
            interp = interpret(text, payload["question_id"], "confirm_answer" if s["state"] == "confirming" else "ask_question",
                               ref, stt["low_probability_words"] if stt else None)
            event_type = interp.pop("event_type")
            payload.update(interp)
    timings["interpret_ms"] = int((time.perf_counter() - t0) * 1000)
    env = EventEnvelope.model_validate({
        "schema_version": "1.0", "event_id": f"evt-{uuid.uuid4().hex}", "session_id": session_id, "event_type": event_type,
        "turn_seq": seq, "occurred_at": datetime.now(timezone.utc),
        "source": {"component": "voice-gateway", "version": __version__,
                   "stt_model": stt["model"] if stt else None, "interpreter": INTERPRETER_VERSION},
        "payload": payload})
    t0 = time.perf_counter()
    with st.db.tx() as c:
        result = engine.process_event(c, st.rules, env)
    timings["route_and_persist_ms"] = int((time.perf_counter() - t0) * 1000)
    result["next_action"] = _attach_audio(request, result["next_action"], timings)
    return {"event": env.model_dump(mode="json"), "result": result, "timings": timings}


@router.post("/interview/sessions/{session_id}/audio", tags=["voice gateway"],
             summary="Upload one spoken answer (microphone recording or synthetic fixture)")
async def audio_turn(session_id: str, request: Request, audio: UploadFile = File(...),
                     input_mode: str = Form("microphone"), interrupted_prompt: bool = Form(False)):
    if input_mode not in ("microphone", "fixture_audio"):
        raise HTTPException(422, "input_mode must be microphone or fixture_audio")
    if not getattr(request.app.state.speech, "enabled", True):
        raise HTTPException(503, "Speech is not available on this server: " + request.app.state.speech.reason
                            + ". Type your answer instead.")
    data = await audio.read()
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "audio too large for this demo (8 MB limit)")
    st = request.app.state
    with st.db.read() as c:
        s = row(c, "SELECT * FROM sessions WHERE id=?", session_id)
    if not s:
        raise NotFound(f"session {session_id} not found")
    digest = hashlib.sha256(data).hexdigest()
    audio_ref = {"kind": "synthetic_fixture" if input_mode == "fixture_audio" else "caller_audio_not_retained",
                 "sha256": digest, "media_type": audio.content_type or "application/octet-stream"}
    if s["retain_audio"]:                      # deliberate opt-in for synthetic test recordings only
        d = st.settings.recordings_dir / session_id
        d.mkdir(parents=True, exist_ok=True)
        name = f"turn-{s['last_seq'] + 1:03d}-{digest[:10]}.audio"
        (d / name).write_bytes(data)
        audio_ref.update(kind="caller_audio_retained", url=f"var/recordings/{session_id}/{name}")
    timings: dict = {}
    t_all = time.perf_counter()
    from starlette.concurrency import run_in_threadpool
    try:
        if not data:
            raise SpeechError("audio_decode", "empty audio upload")
        stt = await run_in_threadpool(st.speech.transcribe, data)
        timings["stt_ms"], timings["audio_duration_ms"] = stt["elapsed_ms"], stt["audio_duration_ms"]
        audio_ref["duration_ms"] = stt["audio_duration_ms"]
        out = await run_in_threadpool(lambda: _turn(request, session_id, text=stt["text"], stt=stt, input_mode=input_mode,
                                                    audio_ref=audio_ref, interrupted=interrupted_prompt, timings=timings))
        out["stt"] = {k: v for k, v in stt.items() if k != "elapsed_ms"}
    except SpeechError as e:
        timings["stt_error"] = str(e)
        out = await run_in_threadpool(lambda: _turn(request, session_id, failure={"stage": e.stage if e.stage != "text_to_speech" else "speech_to_text", "error": str(e)},
                                                    timings=timings))
        out["stt"] = None
    timings["total_ms"] = int((time.perf_counter() - t_all) * 1000)
    return out


@router.post("/interview/sessions/{session_id}/text", tags=["voice gateway"],
             summary="Typed answer (development fallback; does not exercise speech)")
def text_turn(session_id: str, body: TextTurn, request: Request):
    t0 = time.perf_counter()
    out = _turn(request, session_id, text=body.text, input_mode="text_fallback", interrupted=body.interrupted_prompt)
    out["timings"]["total_ms"] = int((time.perf_counter() - t0) * 1000)
    return out


@router.post("/interview/sessions/{session_id}/silence", tags=["voice gateway"],
             summary="The client heard no speech in the listening window")
def silence(session_id: str, request: Request):
    return _turn(request, session_id, text=None)


@router.get("/interview/sessions/{session_id}", tags=["voice gateway"], summary="Caller-side view; also the caller heartbeat")
def session(session_id: str, request: Request, heartbeat: bool = False):
    st = request.app.state
    with st.db.tx() as c:
        if heartbeat:
            c.execute("UPDATE sessions SET claimant_seen_at=? WHERE id=?", (now_iso(), session_id))
        return engine.session_view(c, session_id)


@router.post("/interview/sessions/{session_id}/speak", tags=["voice gateway"],
             summary="Synthesised audio for the session's current prompt")
def speak(session_id: str, request: Request):
    with request.app.state.db.read() as c:
        view = engine.session_view(c, session_id)
    return _attach_audio(request, view["next_action"])


@router.post("/interview/sessions/{session_id}/messages", tags=["human handoff"], summary="Caller sends a chat message to staff")
def claimant_message(session_id: str, body: ChatMessage, request: Request):
    with request.app.state.db.tx() as c:
        h = handoff.current(c, session_id)
        if not h:
            raise Conflict("no handoff exists for this session")
        handoff.post_message(c, h, "claimant", None, body.text)
    return {"ok": True}


@router.get("/voice/tts/{key}.wav", tags=["voice gateway"], summary="Synthesised prompt audio (never caller audio)")
def tts_file(key: str, request: Request):
    if not key.isalnum():
        raise HTTPException(404)
    path = request.app.state.speech.tts_path(key)
    if not path.exists():
        raise HTTPException(404, "no such prompt audio")
    return FileResponse(path, media_type="audio/wav")


@router.get("/voice/fixtures", tags=["voice gateway"], summary="Synthetic audio fixtures available to the demo page")
def fixtures(request: Request):
    import yaml
    path = request.app.state.settings.fixtures_dir / "audio" / "utterances.yaml"
    if not path.exists():
        return []
    items = yaml.safe_load(path.read_text())["utterances"]
    return [{"id": u["id"], "text": u["text"], "url": f"/fixtures/audio/{u['id']}.ogg", "note": u.get("note", "")}
            for u in items if (path.parent / f"{u['id']}.ogg").exists()]


# ------------------------------------------------------------ staff side of the handoff
@router.get("/staff/handoffs", tags=["human handoff"], summary="Staff queue (also sweeps for timeouts)")
def staff_queue(request: Request, who: str = Depends(reviewer)):
    st = request.app.state
    with st.db.tx() as c:
        handoff.sweep(c, st.settings)
        return rows(c, "SELECT h.*, (SELECT COUNT(*) FROM messages m WHERE m.handoff_id=h.id) AS message_count"
                       " FROM handoffs h ORDER BY CASE h.status WHEN 'waiting' THEN 0 WHEN 'accepted' THEN 1 WHEN 'active' THEN 1"
                       " ELSE 2 END, h.requested_at DESC LIMIT 50")


@router.get("/staff/handoffs/{handoff_id}", tags=["human handoff"], summary="Everything staff need to take over")
def staff_handoff(handoff_id: str, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.read() as c:
        h = row(c, "SELECT * FROM handoffs WHERE id=?", handoff_id)
        if not h:
            raise NotFound(f"handoff {handoff_id} not found")
        view = engine.session_view(c, h["session_id"], staff=True)
        views = field_views(c, h["claim_id"])
        return {"handoff": h,
                "transitions": rows(c, "SELECT at, from_status, to_status, actor, note FROM handoff_transitions WHERE handoff_id=? ORDER BY id", handoff_id),
                "messages": rows(c, "SELECT id, sender, sender_id, text, at FROM messages WHERE handoff_id=? ORDER BY id", handoff_id),
                "session": view,
                "collected": [{"field": v["field"], "label": v["label"], "status": v["status"], "value": v["value"]}
                              for v in views.values() if v["status"] != "not_provided"]}


@router.post("/staff/handoffs/{handoff_id}/accept", tags=["human handoff"])
def staff_accept(handoff_id: str, request: Request, who: str = Depends(reviewer)):
    st = request.app.state
    with st.db.tx() as c:
        handoff.sweep(c, st.settings)
        h = handoff.accept(c, handoff_id, who)
    return {"handoff_id": h["id"], "status": h["status"], "accepted_by": who}


@router.post("/staff/handoffs/{handoff_id}/messages", tags=["human handoff"])
def staff_message(handoff_id: str, body: ChatMessage, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        h = row(c, "SELECT * FROM handoffs WHERE id=?", handoff_id)
        if not h:
            raise NotFound(f"handoff {handoff_id} not found")
        handoff.post_message(c, h, "staff", who, body.text)
    return {"ok": True, "status": h["status"]}


@router.post("/staff/handoffs/{handoff_id}/complete", tags=["human handoff"])
def staff_complete(handoff_id: str, body: Note, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        h = handoff.complete(c, handoff_id, who, body.note)
    return {"handoff_id": h["id"], "status": h["status"]}


@router.post("/staff/escalations/{escalation_id}/disposition", tags=["human handoff"],
             summary="Documented human disposition - the only way an escalation is cleared")
def staff_dispose(escalation_id: int, body: Disposition, request: Request, who: str = Depends(reviewer)):
    with request.app.state.db.tx() as c:
        return engine.dispose(c, escalation_id, who, body.disposition, body.note)
