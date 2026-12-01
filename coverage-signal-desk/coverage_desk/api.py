"""Internal HTTP endpoints for the orchestrator (n8n or any scheduler).

Security posture
* Refuses to start without a bearer token of at least 32 characters, read
  from the environment - never from a file in the repository.
* Constant-time token comparison; 401 carries no detail.
* Binds to 127.0.0.1 by default. Expose it only through an authenticated
  private network, never directly to the internet.
* Request bodies are capped; errors return a correlation id, not a traceback.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import uuid
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import cohort, db, outbox, pipeline

TOKEN_ENV = "COVERAGE_DESK_API_TOKEN"
MIN_TOKEN_LEN = 32
MAX_BODY = 16 * 1024
log = logging.getLogger("coverage_desk.api")


def make_handler(*, db_path: str, data_dir: Path, cfg, token: str, crm_path: Path):
    expected = token.encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "coverage-desk"
        sys_version = ""

        def log_message(self, fmt, *args):  # route through logging, never print request bodies
            log.info("%s %s", self.address_string(), fmt % args)

        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            header = self.headers.get("Authorization", "")
            supplied = header[7:].encode() if header.startswith("Bearer ") else b""
            return hmac.compare_digest(supplied, expected)

        def do_GET(self):
            if self.path == "/health":
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorised():
                return self._send(401, {"error": "unauthorised"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._send(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "invalid JSON"})
            routes = {"/internal/ingest": self._ingest, "/internal/cohort": self._cohort,
                      "/internal/outbox": self._outbox}
            route = routes.get(self.path)
            if route is None:
                return self._send(404, {"error": "not found"})
            conn = db.connect(db_path)
            try:
                return self._send(200, route(conn, body))
            except pipeline.AlreadyRunning as exc:
                return self._send(409, {"error": str(exc)})
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            except Exception:
                ref = uuid.uuid4().hex[:12]
                log.exception("request failed ref=%s", ref)
                return self._send(500, {"error": "internal error", "ref": ref})
            finally:
                conn.close()

        def _ingest(self, conn, body):
            with pipeline.run_guard(conn, "ingest") as stats:
                stats.update(pipeline.ingest(conn, data_dir, cfg))
            return stats

        def _cohort(self, conn, body):
            day = date.fromisoformat(body["cohort_date"]) if body.get("cohort_date") else date.today()
            with pipeline.run_guard(conn, "cohort") as stats:
                res = cohort.build(conn, day, cfg, run_id=stats["run_id"], preview=bool(body.get("preview")))
                stats.update(cohort_date=day.isoformat(), size=len(res.entries), already_frozen=res.already_frozen,
                             short_reason=res.short_reason, exclusions=res.exclusions)
            return stats

        def _outbox(self, conn, body):
            with pipeline.run_guard(conn, "outbox") as stats:
                stats.update(outbox.drain(conn, outbox.JsonlCRM(crm_path), limit=int(body.get("limit", 200))))
            return stats

    return Handler


def serve(*, db_path: str, data_dir: Path, cfg, crm_path: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    token = os.environ.get(TOKEN_ENV, "")
    if len(token) < MIN_TOKEN_LEN:
        raise SystemExit(f"refusing to start: set {TOKEN_ENV} to a random value of at least {MIN_TOKEN_LEN} characters")
    handler = make_handler(db_path=db_path, data_dir=data_dir, cfg=cfg, token=token, crm_path=crm_path)
    httpd = ThreadingHTTPServer((host, port), handler)
    log.info("listening on http://%s:%d", host, port)
    httpd.serve_forever()
