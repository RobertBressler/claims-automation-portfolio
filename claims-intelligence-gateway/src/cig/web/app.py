"""FastAPI application: adjuster dashboard + mounted claims-system simulator + background workers."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import queue
import secrets
import threading
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import audit
from ..config import Settings, load_settings
from ..db import connect
from ..integration import outbox
from ..integration.claims_client import ClaimsClient
from ..llm.base import ProviderError
from ..llm.factory import build_provider
from ..models import DOC_TYPE_LABELS, FIELD_LABELS, ValidationIssue
from ..pipeline import Gateway
from ..retrieval import search as R
from ..review import service as review
from ..security.egress import guard_existing, guarded_client
from ..simulator.app import create_app as create_simulator

HERE = Path(__file__).parent
STATUS_LABELS = {"pending_review": "Pending review", "needs_info": "Info requested", "approved": "Accepted",
                 "rejected": "Rejected", "queued": "Queued", "processing": "Processing", "failed": "Failed"}


def _secret(settings: Settings) -> bytes:
    p = settings.data_dir / "session.key"
    if not p.exists():
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        p.write_bytes(secrets.token_bytes(32))
        os.chmod(p, 0o600)
    return p.read_bytes()


def _integration_token(settings: Settings) -> str:
    """Use the configured token, or a random per-install one instead of the published default."""
    if settings.claims_api_token != Settings.claims_api_token:
        return settings.claims_api_token
    p = settings.data_dir / "integration.key"
    if not p.exists():
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_urlsafe(32))
        os.chmod(p, 0o600)
    return p.read_text().strip()


def highlight(text: str, marks: list[tuple[int, int, str, str]]) -> str:
    """HTML for `text` with <mark> elements for evidence spans (key) and flagged text (class)."""
    points = sorted({0, len(text), *[m[0] for m in marks], *[m[1] for m in marks]})
    out = []
    for a, b in zip(points, points[1:], strict=False):
        seg = html.escape(text[a:b])
        cover = [m for m in marks if m[0] <= a and m[1] >= b]
        if cover:
            keys = " ".join(sorted({m[2] for m in cover}))
            cls = " ".join(sorted({m[3] for m in cover}))
            out.append(f'<mark class="{cls}" data-keys="{keys}">{seg}</mark>')
        else:
            out.append(seg)
    return "".join(out)


def create_app(settings: Settings | None = None, *, claims_http=None, start_workers: bool = True) -> FastAPI:
    settings = settings or load_settings()
    conn = connect(settings.db_path)
    blocked_cb = lambda target: audit.record(conn, "egress-guard", "egress.blocked", target)  # noqa: E731
    try:
        provider = build_provider(settings, on_block=blocked_cb)
        provider_error = None
    except ProviderError as e:
        from ..llm.mock import MockProvider
        provider, provider_error = MockProvider(), str(e)
    token = _integration_token(settings)
    sim_app = create_simulator(settings.claims_db_path, token)
    inprocess = claims_http == "inprocess"  # tests: call the mounted simulator through the app itself
    if claims_http is None:
        claims_http = guarded_client(settings.allowed_hosts, timeout=3.0, on_block=blocked_cb)
    elif not inprocess:
        guard_existing(claims_http, settings.allowed_hosts | {"testserver"}, blocked_cb)
    claims = ClaimsClient(None if inprocess else claims_http, settings.claims_api_base, token)
    gw = Gateway(settings, conn, provider, claims)
    secret = _secret(settings)

    app = FastAPI(title="Claims Intelligence Gateway", docs_url="/api/docs", redoc_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.mount("/sim", sim_app)
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters['fromjson'] = json.loads
    templates.env.globals.update(FIELD_LABELS=FIELD_LABELS, DOC_TYPE_LABELS=DOC_TYPE_LABELS, STATUS_LABELS=STATUS_LABELS)

    jobs: queue.Queue[str] = queue.Queue()
    stop = threading.Event()

    def processor():
        while not stop.is_set():
            try:
                doc_id = jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                gw.process(doc_id)
            except Exception as e:  # noqa: BLE001 - keep the worker alive, record the failure
                conn.execute("UPDATE documents SET status='failed' WHERE id=?", (doc_id,))
                audit.record(conn, "pipeline", "document.processing_failed", doc_id, error=type(e).__name__)

    def dispatcher():
        while not stop.wait(1.0):
            try:
                outbox.dispatch_due(conn, claims)
            except Exception as e:  # noqa: BLE001
                audit.record(conn, "integration", "dispatcher.error", None, error=type(e).__name__)

    app.state.gw, app.state.jobs, app.state.stop, app.state.claims = gw, jobs, stop, claims
    if inprocess:
        from fastapi.testclient import TestClient
        claims.http = guard_existing(TestClient(app), settings.allowed_hosts | {"testserver"}, blocked_cb)
    if start_workers:
        @app.on_event("startup")
        def _start():
            for row in conn.execute("SELECT id FROM documents WHERE status IN ('queued','processing') ORDER BY rowid"):
                jobs.put(row["id"])
            threading.Thread(target=processor, daemon=True).start()
            threading.Thread(target=dispatcher, daemon=True).start()

        @app.on_event("shutdown")
        def _stop():
            stop.set()

    # ------------------------------------------------------------------ session helpers
    SESSION_TTL_S = 8 * 3600

    def sign(value: str) -> str:
        return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()

    def session(request: Request) -> tuple[str, str] | None:
        """Return (actor, nonce) for a valid, unexpired session cookie."""
        raw = request.cookies.get("cig_session", "")
        parts = raw.split("|")
        if len(parts) != 4:
            return None
        actor, issued, nonce, sig = parts
        if not hmac.compare_digest(sig, sign(f"{actor}|{issued}|{nonce}")) or actor not in review.USERS:
            return None
        if not issued.isdigit() or time.time() - int(issued) > SESSION_TTL_S:
            return None
        return actor, nonce

    def current_user(request: Request) -> str | None:
        s_ = session(request)
        return s_[0] if s_ else None

    def csrf_token(request: Request) -> str:
        s_ = session(request)
        return sign(f"csrf:{s_[1]}") if s_ else ""

    def require(request: Request, token: str) -> str:
        actor = current_user(request)
        if not actor:
            raise review.ReviewError("sign in as a claims user first", 401)
        if not hmac.compare_digest(token or "", csrf_token(request)):
            raise review.ReviewError("form expired or forged (CSRF check failed); reload the page", 403)
        return actor

    def render(request: Request, name: str, **ctx):
        actor = current_user(request)
        if actor is None and name != "inbox.html":
            return back("/", err="Sign in to view claim documents")
        ctx.update(request=request, user=review.USERS.get(actor) | {"id": actor} if actor else None,
                   csrf=csrf_token(request), provider=provider, provider_error=provider_error, settings=settings,
                   flash=request.query_params.get("msg"), error=request.query_params.get("err"))
        return templates.TemplateResponse(request, name, ctx)

    def back(url: str, msg: str | None = None, err: str | None = None):
        from urllib.parse import urlencode
        q = urlencode({k: v for k, v in (("msg", msg), ("err", err)) if v})
        return RedirectResponse(f"{url}?{q}" if q else url, status_code=303)

    @app.exception_handler(review.ReviewError)
    async def review_error(request: Request, exc: review.ReviewError):
        if request.headers.get("accept", "").startswith("application/json"):
            return JSONResponse({"detail": str(exc)}, status_code=exc.status)
        path = urlsplit(request.headers.get("referer") or "/").path or "/"
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            path = "/"
        resp = back(path, err=str(exc))
        resp.status_code = 303
        return resp

    # ------------------------------------------------------------------ pages
    def inbox_rows():
        rows = conn.execute(
            "SELECT d.id, d.filename, d.source, d.received_at, d.status AS doc_status, w.id AS wid, w.status, "
            "w.document_type, w.claim_number, w.matched_claim, w.issues FROM documents d "
            "LEFT JOIN work_items w ON w.document_id = d.id ORDER BY d.rowid").fetchall()
        out = []
        for r in rows:
            issues = [ValidationIssue(**i) for i in json.loads(r["issues"])] if r["issues"] else []
            out.append(dict(r) | {"blocking": sum(i.severity == "blocking" for i in issues),
                                  "warnings": sum(i.severity == "warning" for i in issues),
                                  "codes": sorted({i.code for i in issues})})
        return out

    @app.get("/", response_class=HTMLResponse)
    def inbox(request: Request, view: str = "all"):
        rows = inbox_rows() if current_user(request) else []
        counts = Counter(r["status"] or r["doc_status"] for r in rows)
        if view == "queue":
            rows = [r for r in rows if r["status"] in ("pending_review", "needs_info")]
        posting = Counter(r["status"] for r in conn.execute("SELECT status FROM outbox"))
        busy = any(r["doc_status"] in ("queued", "processing") for r in rows)
        return render(request, "inbox.html", rows=rows, counts=counts, posting=posting, view=view, busy=busy)

    @app.get("/documents/{doc_id}", response_class=HTMLResponse)
    def document(request: Request, doc_id: str):
        doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not doc:
            return back("/", err="document not found")
        item = conn.execute("SELECT * FROM work_items WHERE document_id=?", (doc_id,)).fetchone()
        ext_row, ex = gw.latest_extraction(doc_id)
        issues = [ValidationIssue(**i) for i in json.loads(item["issues"])] if item else []
        findings = json.loads(item["injection_findings"]) if item else []
        marks = [(f.span[0], f.span[1], f.name, "ev") for f in ex.fields.values() if f.span and f.status != "absent"]
        marks += [(li.span[0], li.span[1], f"line_{i}", "ev") for i, li in enumerate(ex.line_items) if li.span]
        marks += [(m.span[0], m.span[1], m.name, "ev") for m in ex.missing_information if m.span]
        marks += [(f["start"], f["end"], "inj", "inj") for f in findings]
        attempts = json.loads(ext_row["attempts"]) if ext_row else []
        claim_file = None
        if item and (item["matched_claim"]):
            try:
                claim_file = claims.get_claim(item["matched_claim"])
            except Exception:  # noqa: BLE001
                claim_file = None
        wid = item["id"] if item else -1
        corrections = conn.execute("SELECT * FROM corrections WHERE work_item_id=? ORDER BY id", (wid,)).fetchall()
        decisions = conn.execute("SELECT * FROM decisions WHERE work_item_id=? ORDER BY id", (wid,)).fetchall()
        post = conn.execute("SELECT * FROM outbox WHERE work_item_id=?", (wid,)).fetchone()
        trail = conn.execute("SELECT * FROM audit_log WHERE subject IN (?, ?) OR subject LIKE ? ORDER BY seq",
                             (doc_id, f"work_item:{wid}", f"outbox:{post['id'] if post else -1}")).fetchall()
        request_text = review.default_request_text(item, ex) if item else ""
        refs = R.search(conn, request.query_params.get("q", ""), 5) if request.query_params.get("q") else []
        return render(request, "document.html", doc=doc, item=item, ex=ex, issues=issues, findings=findings,
                      text_html=highlight(doc["masked_text"], marks), ext_row=ext_row, attempts=attempts,
                      claim_file=claim_file, corrections=corrections, decisions=decisions, post=post, trail=trail,
                      request_text=request_text, refs=refs, q=request.query_params.get("q", ""),
                      blocking=[i for i in issues if i.severity == "blocking"],
                      redactions=json.loads(doc["redactions"]), busy=doc["status"] in ("queued", "processing"),
                      not_approvable=review.NOT_APPROVABLE)

    @app.get("/transactions", response_class=HTMLResponse)
    def transactions(request: Request):
        rows = conn.execute("SELECT o.*, w.document_id FROM outbox o JOIN work_items w ON w.id = o.work_item_id "
                            "ORDER BY o.id DESC").fetchall()
        try:
            postings, fault = claims.postings(), claims.get_fault()
        except Exception as e:  # noqa: BLE001
            postings, fault = [], {"mode": f"unreachable ({type(e).__name__})", "remaining": 0}
        return render(request, "transactions.html", rows=rows, postings=postings, fault=fault,
                      busy=any(r["status"] in ("pending", "retry", "sending") for r in rows))

    @app.get("/audit", response_class=HTMLResponse)
    def audit_page(request: Request):
        ok, bad = audit.verify_chain(conn)
        rows = conn.execute("SELECT * FROM audit_log ORDER BY seq DESC LIMIT 400").fetchall()
        return render(request, "audit.html", rows=rows, chain_ok=ok, bad_seq=bad)

    @app.get("/reference", response_class=HTMLResponse)
    def reference(request: Request, q: str = ""):
        results = R.search(conn, q, 8) if q else []
        sections = R.manual_sections()
        return render(request, "reference.html", q=q, results=results, sections=sections, fees=R.fee_schedule(),
                      label=R.FICTIONAL_LABEL)

    # ------------------------------------------------------------------ actions
    @app.post("/login")
    def login(request: Request, user: str = Form(...)):
        if user not in review.USERS:
            return back("/", err="unknown user")
        resp = back("/", msg=f"Signed in as {review.USERS[user]['name']}")
        issued, nonce = str(int(time.time())), secrets.token_hex(16)
        resp.set_cookie("cig_session", f"{user}|{issued}|{nonce}|{sign(f'{user}|{issued}|{nonce}')}", httponly=True,
                        samesite="strict", max_age=SESSION_TTL_S, secure=request.url.scheme == "https")
        audit.record(conn, user, "session.sign_in")
        return resp

    @app.post("/logout")
    def logout(request: Request):
        resp = back("/", msg="Signed out")
        resp.delete_cookie("cig_session")
        return resp

    @app.post("/documents/upload")
    async def upload(request: Request, csrf: str = Form(""), text: str = Form(""), file: UploadFile | None = None):
        actor = require(request, csrf)
        name = "pasted-text.txt"
        if file is not None and file.filename:
            data = await file.read(200_001)
            if len(data) > 200_000:
                return back("/", err="file too large (200 KB limit for this demo)")
            text, name = data.decode("utf-8", errors="replace"), Path(file.filename).name[:80]
        if not text.strip() and file is None:
            return back("/", err="paste text or choose a .txt file")
        doc_id = gw.ingest(name, text, "upload")
        audit.record(conn, actor, "document.uploaded", doc_id)
        jobs.put(doc_id)
        return back(f"/documents/{doc_id}", msg="Received; extraction is running")

    @app.post("/demo/load-samples")
    def load_samples(request: Request, csrf: str = Form("")):
        actor = require(request, csrf)
        ids = gw.ingest_samples()
        for d in ids:
            jobs.put(d)
        audit.record(conn, actor, "demo.samples_loaded", None, count=len(ids))
        return back("/", msg=f"Loaded {len(ids)} synthetic documents; processing in order")

    @app.post("/documents/{doc_id}/reprocess")
    def reprocess(request: Request, doc_id: str, csrf: str = Form("")):
        actor = require(request, csrf)
        item = conn.execute("SELECT status FROM work_items WHERE document_id=?", (doc_id,)).fetchone()
        if item and item["status"] in ("approved", "rejected"):
            return back(f"/documents/{doc_id}", err="decided documents cannot be reprocessed")
        conn.execute("UPDATE documents SET status='queued' WHERE id=?", (doc_id,))
        audit.record(conn, actor, "document.reprocess_requested", doc_id)
        jobs.put(doc_id)
        return back(f"/documents/{doc_id}", msg="Re-queued for extraction")

    @app.post("/work-items/{wid}/correct")
    def correct(request: Request, wid: int, csrf: str = Form(""), field: str = Form(...), value: str = Form(""),
                reason: str = Form(""), version: int = Form(...)):
        actor = require(request, csrf)
        item = conn.execute("SELECT document_id FROM work_items WHERE id=?", (wid,)).fetchone()
        review.correct(gw, wid, field, value, reason, actor, version)
        return back(f"/documents/{item['document_id']}", msg=f"{FIELD_LABELS.get(field, field)} corrected; validation re-run")

    @app.post("/work-items/{wid}/decide")
    async def decide(request: Request, wid: int):
        form = await request.form()
        actor = require(request, str(form.get("csrf", "")))
        item = conn.execute("SELECT document_id FROM work_items WHERE id=?", (wid,)).fetchone()
        if not item:
            raise review.ReviewError("work item not found", 404)
        overrides = {k[len("override_"):]: str(v) for k, v in form.items() if k.startswith("override_")}
        review.decide(gw, wid, str(form.get("decision", "")), actor, int(form.get("version", -1)), overrides,
                      reason=str(form.get("reason", "")), request_text=str(form.get("request_text", "")))
        label = {"approve": "Accepted; posting queued for the claims system", "reject": "Rejected",
                 "request_info": "Information request recorded"}[str(form.get("decision"))]
        return back(f"/documents/{item['document_id']}", msg=label)

    @app.post("/transactions/{oid}/requeue")
    def requeue(request: Request, oid: int, csrf: str = Form("")):
        actor = require(request, csrf)
        ok = outbox.requeue(conn, oid, actor)
        return back("/transactions", msg="Re-queued" if ok else None, err=None if ok else "only dead-lettered postings can be re-queued")

    @app.post("/transactions/faults")
    def faults(request: Request, csrf: str = Form(""), mode: str = Form(""), count: int = Form(1)):
        actor = require(request, csrf)
        claims.set_fault(mode or None, count)
        audit.record(conn, actor, "demo.fault_injected", "claims-system", mode=mode or None, count=count)
        return back("/transactions", msg=f"Claims system will {'fail the next ' + str(count) + ' posting(s): ' + mode if mode else 'behave normally'}")

    @app.get("/api/documents/{doc_id}/status")
    def doc_status(request: Request, doc_id: str):
        if not current_user(request):
            return JSONResponse({"detail": "sign in required"}, status_code=401)
        r = conn.execute("SELECT status FROM documents WHERE id=?", (doc_id,)).fetchone()
        return {"status": r["status"] if r else None}

    return app


def main() -> None:  # pragma: no cover - used by ./cig start
    import uvicorn
    settings = load_settings()
    host_port = settings.claims_api_base.split("//", 1)[1].split("/", 1)[0]
    host, _, port = host_port.partition(":")
    bind = os.environ.get("CIG_BIND_HOST", host)  # containers bind 0.0.0.0; Compose publishes on 127.0.0.1 only
    uvicorn.run(create_app(settings), host=bind, port=int(port or 8765), log_level="warning")


if __name__ == "__main__":  # pragma: no cover
    main()
