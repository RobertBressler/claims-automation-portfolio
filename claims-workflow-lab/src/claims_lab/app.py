"""Application factory: wires both workflows, the static UI and the background workers."""
from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .db import Database
from .interview import api as interview_api
from .interview import flow, handoff
from .interview.rules import load_rules
from .settings import Settings
from .workbench import api as workbench_api
from .workbench import delivery
from .workbench.claims import Conflict, Invalid, NotFound

STATIC = Path(__file__).parent / "static"

DESCRIPTION = """
**Synthetic demo - no real claims, callers or carriers.**

Two workflows share one versioned JSON contract:

* **Workflow A - intake and exception workbench**: `/api/v1/intake/*`, `/api/v1/claims/*`
* **Workflow B - voice interview**: `/api/v1/interview/*`, `/api/v1/staff/*`

The receiving "claims system" and the "policy API" are project-local simulators
(see the separate simulator docs on the simulator port). Nothing here makes a
coverage, compensability, benefit or medical decision.
"""


def create_app(settings: Settings | None = None, speech=None) -> FastAPI:
    settings = settings or Settings()
    db = Database(settings.db_path)
    stop = threading.Event()

    def delivery_worker() -> None:
        while not stop.wait(1.0):
            try:
                delivery.run_due(db, settings)
            except Exception as e:  # keep the worker alive; the outbox row keeps the state
                print(f"[delivery-worker] {type(e).__name__}: {e}", flush=True)

    def handoff_worker() -> None:
        while not stop.wait(2.0):
            try:
                with db.tx() as c:
                    handoff.sweep(c, settings)
            except Exception as e:
                print(f"[handoff-worker] {type(e).__name__}: {e}", flush=True)

    def warm_speech() -> None:
        """Load models and pre-synthesise the fixed prompts so emergency guidance is never waiting on TTS."""
        if not app.state.speech_enabled:
            return
        try:
            texts = [q.prompt for q in flow.QUESTIONS] + list(app.state.rules.emergency_instructions.values()) + [
                flow.HANDOFF_REQUESTED, flow.HANDOFF_WAITING, flow.HANDOFF_UNAVAILABLE, flow.STOPPED, flow.CLOSING,
                flow.SPEECH_FAILURE, flow.CAPACITY_CLARIFY]
            for t in texts:
                if stop.is_set():
                    return
                app.state.speech.synthesize(t.strip())
            app.state.speech._load_stt()
            app.state.speech_ready = True
        except Exception as e:
            app.state.speech_error = f"{type(e).__name__}: {e}"
            print(f"[speech-warmup] {app.state.speech_error}", flush=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        recovered = delivery.recover_after_restart(db)
        if recovered:
            print(f"[startup] recovered {recovered} in-flight deliveries", flush=True)
        threads = []
        if settings.background_workers:
            threads = [threading.Thread(target=f, daemon=True) for f in (delivery_worker, handoff_worker, warm_speech)]
            for t in threads:
                t.start()
        yield
        stop.set()

    app = FastAPI(title="Claims Workflow Lab", version=__version__, description=DESCRIPTION, lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.rules = load_rules(str(settings.rules_path))
    app.state.speech_ready = False
    app.state.speech_error = None
    if speech is None:
        from .interview.speech import build_speech
        speech = build_speech(settings)
    app.state.speech = speech
    app.state.speech_enabled = getattr(speech, "enabled", True)

    @app.exception_handler(Conflict)
    async def _conflict(request: Request, e: Conflict):
        return JSONResponse({"error": str(e), "reasons": e.reasons}, status_code=409)

    @app.exception_handler(Invalid)
    async def _invalid(request: Request, e: Invalid):
        return JSONResponse({"error": str(e)}, status_code=422)

    @app.exception_handler(NotFound)
    async def _notfound(request: Request, e: NotFound):
        return JSONResponse({"error": str(e)}, status_code=404)

    app.include_router(workbench_api.router)
    app.include_router(interview_api.router)

    @app.get("/api/v1/health", tags=["meta"])
    def health():
        return {"ok": True, "version": __version__, "rule_version": app.state.rules.version,
                "speech_enabled": app.state.speech_enabled,
                "speech_disabled_reason": None if app.state.speech_enabled else app.state.speech.reason,
                "speech_ready": app.state.speech_ready, "speech_error": app.state.speech_error,
                "synthetic_demo": True}

    @app.get("/api/v1/rules", tags=["meta"], summary="The escalation rules in force (human-readable summary)")
    def rules():
        rs = app.state.rules
        return {"version": rs.version, "system_conditions": rs.system_conditions,
                "rules": [{"reason_code": r.reason_code, "category": r.category, "priority": r.priority,
                           "required_action": r.required_action, "subject": r.subject, "timing": r.timing,
                           "description": r.description, "examples": r.examples} for r in rs.rules]}

    for name in ("index", "workbench", "interview"):
        def page(name=name):
            return FileResponse(STATIC / f"{name}.html")
        app.get("/" if name == "index" else f"/{name}", include_in_schema=False)(page)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    if (settings.fixtures_dir / "audio").exists():
        app.mount("/fixtures/audio", StaticFiles(directory=settings.fixtures_dir / "audio"), name="fixtures")
    return app


def app_from_env() -> FastAPI:
    return create_app()
