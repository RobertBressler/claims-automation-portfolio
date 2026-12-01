import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from coverage_desk import api, db
from tests.conftest import DEMO_DAY, SYNTHETIC

TOKEN = "t" * 40


@pytest.fixture
def server(tmp_path, cfg):
    path = tmp_path / "api.sqlite3"
    c = db.connect(path)
    db.init(c)
    c.close()
    handler = api.make_handler(db_path=str(path), data_dir=SYNTHETIC, cfg=cfg, token=TOKEN,
                               crm_path=tmp_path / "crm.jsonl")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def call(base, path, body=None, token=TOKEN, raw=None):
    data = raw if raw is not None else json.dumps(body or {}).encode()
    req = urllib.request.Request(base + path, data=data, method="POST")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


@pytest.mark.parametrize("token", [None, "wrong", TOKEN[:-1]])
def test_requests_without_the_right_token_are_refused(server, token):
    assert call(server, "/internal/ingest", token=token) == (401, {"error": "unauthorised"})


def test_health_needs_no_token_and_leaks_nothing(server):
    with urllib.request.urlopen(server + "/health") as r:
        assert json.loads(r.read()) == {"ok": True}
        assert r.headers["Server"].strip() == "coverage-desk"


def test_orchestrated_day(server):
    status, ingest = call(server, "/internal/ingest")
    assert status == 200 and ingest["files_new"] > 0
    status, built = call(server, "/internal/cohort", {"cohort_date": DEMO_DAY.isoformat()})
    assert status == 200 and built["size"] > 0
    status, replay = call(server, "/internal/cohort", {"cohort_date": DEMO_DAY.isoformat()})
    assert status == 200 and replay["already_frozen"] is True
    assert call(server, "/internal/outbox")[0] == 200


def test_bad_input_is_a_clean_4xx(server):
    assert call(server, "/internal/cohort", {"cohort_date": "2026-11-28"})[0] == 400     # weekend
    assert call(server, "/internal/cohort", raw=b"{nope")[0] == 400
    assert call(server, "/internal/nothing")[0] == 404
    assert call(server, "/internal/ingest", raw=b"x" * (api.MAX_BODY + 1))[0] == 413


def test_server_refuses_to_start_with_a_weak_token(monkeypatch, tmp_path, cfg):
    monkeypatch.setenv(api.TOKEN_ENV, "short")
    with pytest.raises(SystemExit, match="refusing to start"):
        api.serve(db_path=str(tmp_path / "x.db"), data_dir=SYNTHETIC, cfg=cfg, crm_path=tmp_path / "c")
