from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from coverage_desk import config, db, pipeline
from coverage_desk.config import Config
from coverage_desk.models import LicenseEvent

ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC = ROOT / "data" / "synthetic"
DEMO_DAY = date.fromisoformat(json.loads((SYNTHETIC / "MANIFEST.json").read_text())["demo_cohort_date"])


@pytest.fixture
def cfg() -> Config:
    return config.load()


@pytest.fixture
def cfg_with():
    """Config with overrides: cfg_with(cohort={'target': 3})."""
    def make(**sections) -> Config:
        raw = copy.deepcopy(config.load().raw)
        for key, value in sections.items():
            raw[key] = {**raw[key], **value} if isinstance(value, dict) else value
        config.validate(raw)
        return Config(raw)
    return make


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.sqlite3")
    db.init(c)
    yield c
    c.close()


@pytest.fixture
def loaded(conn, cfg):
    """A database with the whole synthetic data set ingested."""
    pipeline.ingest(conn, SYNTHETIC, cfg)
    return conn


def event(**kw) -> LicenseEvent:
    base = dict(jurisdiction="NB", license_type="PC", license_no="PC90001", trade="plumbing",
                freshness="ORIGINAL_DATE", event_date="2026-11-20", first_seen_date=None,
                legal_name="Test Plumbing LLC", phone="(201) 555-0150", street="10 Quarry St",
                city="Harlow", postal="00011", entity_id=None)
    base.update(kw)
    return LicenseEvent(**base)


def add_business(conn, ev: LicenseEvent) -> int:
    """Resolve + store one licence event the way the pipeline does."""
    with db.tx(conn):
        fid = conn.execute("INSERT INTO source_file (kind, filename, sha256, ingested_at)"
                           " VALUES ('test', 't.csv', ?, 'now')", (ev.ref + str(id(ev)),)).lastrowid
        rid = conn.execute("INSERT INTO source_record (source_file_id, row_number, payload) VALUES (?, 1, '{}')",
                           (fid,)).lastrowid
        stats: dict = {}
        pipeline._store_event(conn, ev, rid, stats)
    row = conn.execute("SELECT canonical_id FROM regulatory_event WHERE license_no = ?", (ev.license_no,)).fetchone()
    return row["canonical_id"]
