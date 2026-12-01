import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cig.config import load_settings
from cig.db import connect
from cig.integration.claims_client import ClaimsClient
from cig.llm.mock import MockProvider
from cig.pipeline import Gateway
from cig.security.egress import guard_existing
from cig.simulator.app import create_app as create_sim

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 11, 30)


@pytest.fixture
def settings(tmp_path):
    return load_settings(data_dir=tmp_path, as_of=AS_OF, llm_provider="mock", claims_api_base="http://testserver/sim")


@pytest.fixture
def sim(tmp_path, settings):
    app = create_sim(tmp_path / "claims.sqlite3", settings.claims_api_token, timeout_sleep_s=0.3)
    client = TestClient(app)
    guard_existing(client, frozenset({"testserver"}))
    return client


@pytest.fixture
def claims(sim, settings):
    return ClaimsClient(sim, "http://testserver", settings.claims_api_token)


def make_gateway(settings, claims, provider=None):
    return Gateway(settings, connect(settings.db_path), provider or MockProvider(), claims)


@pytest.fixture
def gateway(settings, claims):
    return make_gateway(settings, claims)


@pytest.fixture
def manifest():
    return {e["doc_id"]: e for e in json.loads((ROOT / "data" / "manifest.json").read_text())}


@pytest.fixture
def web(settings):
    from cig.web.app import create_app
    app = create_app(settings, claims_http="inprocess", start_workers=False)
    client = TestClient(app)
    return app, client


def sign_in(client, user="a.rivera"):
    client.post("/login", data={"user": user})
    page = client.get("/").text
    import re
    return re.search(r'name="csrf" value="([0-9a-f]+)"', page).group(1)
