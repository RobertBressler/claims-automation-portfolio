#!/usr/bin/env python3
"""Idempotency and duplicate-posting check for the downstream integration.

Runs entirely in-process with the mock extractor (no model, no network):
  1. load a dataset, process it, and accept every document that has no blocking exception;
  2. deliver the postings while the simulated claims system fails in each mode
     (503, response lost after commit, client timeout after commit, crash mid-delivery);
  3. try to accept the same work item twice and to replay a key with a different body.
Exit code 0 only if every accepted item is delivered exactly once.

Usage: uv run python scripts/reliability_check.py [--data DIR]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from cig.config import ROOT, load_settings
from cig.db import connect
from cig.integration import outbox
from cig.integration.claims_client import ClaimsClient, PermanentError
from cig.llm.mock import MockProvider
from cig.pipeline import Gateway
from cig.review import service as review
from cig.security.egress import guard_existing
from cig.simulator.app import create_app as create_sim


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "data"))
    a = ap.parse_args()
    data = Path(a.data)
    claims_file = data / "claims.json"
    tmp = Path(tempfile.mkdtemp(prefix="cig-reliability-"))
    s = load_settings(data_dir=tmp, as_of=date(2026, 11, 30), llm_provider="mock")
    sim_app = create_sim(tmp / "claims.sqlite3", s.claims_api_token, timeout_sleep_s=1.0,
                         seed_claims=json.loads(claims_file.read_text()) if claims_file.exists() else None)
    http = guard_existing(TestClient(sim_app), frozenset({"testserver"}))
    claims = ClaimsClient(http, "http://testserver", s.claims_api_token)
    gw = Gateway(s, connect(s.db_path), MockProvider(), claims)

    accepted = []
    for e in json.loads((data / "manifest.json").read_text()):
        gw.ingest(e["doc_id"], (data / "documents" / f"{e['doc_id']}.txt").read_text(encoding="utf-8"), "sample", e["doc_id"])
        wid = gw.process(e["doc_id"])
        item = gw.conn.execute("SELECT * FROM work_items WHERE id=?", (wid,)).fetchone()
        if item["matched_claim"] and not any(i["severity"] == "blocking" for i in json.loads(item["issues"])):
            review.decide(gw, wid, "approve", "a.rivera", item["version"])
            accepted.append(wid)
    checks: list[tuple[str, bool, str]] = []
    if len(accepted) < 4:
        print("not enough clean documents in the dataset to exercise every failure mode")
        return 2

    # second acceptance of the same item must be refused
    first = gw.conn.execute("SELECT * FROM work_items WHERE id=?", (accepted[0],)).fetchone()
    try:
        review.decide(gw, accepted[0], "approve", "a.rivera", first["version"])
        checks.append(("second acceptance of the same item refused", False, "it was accepted again"))
    except review.ReviewError as err:
        checks.append(("second acceptance of the same item refused", err.status == 409, f"HTTP-style status {err.status}"))

    now = datetime.now(UTC)
    claims.set_fault("error_503", 1)
    outbox.dispatch_due(gw.conn, claims, now)                      # one row fails with 503, others deliver
    claims.set_fault("lose_response", 1)
    gw.conn.execute("UPDATE outbox SET status='pending', next_attempt_at=? WHERE status='retry'", (now.isoformat(),))
    outbox.dispatch_due(gw.conn, claims, now + timedelta(seconds=1))   # committed downstream, reply lost
    # client timeout after the claims system committed: send the request, then fail as a read timeout would
    # (the in-process test transport does not enforce client timeouts, so this is simulated explicitly)
    real_post = http.post

    def post_then_time_out(*args, **kwargs):
        http.post = real_post
        real_post(*args, **kwargs)
        raise httpx.ReadTimeout("simulated: reply not received within the client timeout")
    http.post = post_then_time_out
    gw.conn.execute("UPDATE outbox SET status='pending', next_attempt_at=? WHERE status='retry'", (now.isoformat(),))
    outbox.dispatch_due(gw.conn, claims, now + timedelta(seconds=2))
    http.post = real_post
    # crash mid-delivery: a row left in 'sending' must be reclaimed after its lease
    stale = (now - timedelta(minutes=5)).isoformat(timespec="seconds")
    gw.conn.execute("UPDATE outbox SET status='sending', updated_at=? WHERE id=(SELECT MIN(id) FROM outbox "
                    "WHERE status='delivered')", (stale,))
    for k in range(1, 8):  # let retries run to completion
        outbox.dispatch_due(gw.conn, claims, now + timedelta(minutes=10 * k))

    rows = gw.conn.execute("SELECT * FROM outbox").fetchall()
    postings = claims.postings()
    per_key = Counter(p["idempotency_key"] for p in postings)
    replays = sum(1 for r in rows if r["receipt"] and json.loads(r["receipt"]).get("idempotent_replay"))
    checks += [
        ("every accepted item delivered", all(r["status"] == "delivered" for r in rows) and len(rows) == len(accepted),
         f"{sum(r['status'] == 'delivered' for r in rows)}/{len(accepted)} delivered"),
        ("exactly one downstream posting per accepted item", len(postings) == len(accepted) and max(per_key.values()) == 1,
         f"{len(postings)} postings for {len(accepted)} items"),
        ("retries after lost/slow responses returned the original receipt", replays >= 2, f"{replays} replayed receipts"),
    ]
    try:
        claims.post(rows[0]["claim_number"], rows[0]["idempotency_key"], '{"tampered": true}')
        checks.append(("reused key with a different body rejected", False, "accepted"))
    except PermanentError as err:
        checks.append(("reused key with a different body rejected", "409" in str(err), str(err)[:40]))

    width = max(len(c[0]) for c in checks)
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}  {detail}")
    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
