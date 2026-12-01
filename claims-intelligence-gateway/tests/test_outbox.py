"""Guarded downstream integration: retries, lost responses, dead letters, idempotency."""

from datetime import UTC, datetime, timedelta

import pytest

from cig.integration import outbox
from cig.review import service as review


@pytest.fixture
def approved(gateway):
    gateway.ingest_samples()
    for d in ("c1-froi", "c1-wage"):
        gateway.process(d)
        it = gateway.conn.execute("SELECT * FROM work_items WHERE document_id=?", (d,)).fetchone()
        review.decide(gateway, it["id"], "approve", "a.rivera", it["version"])
    return gateway


def rows(gw):
    return {r["id"]: r for r in gw.conn.execute("SELECT * FROM outbox")}


def later(s):
    return datetime.now(UTC) + timedelta(seconds=s)


def test_happy_path_delivers_with_receipt(approved, claims):
    outbox.dispatch_due(approved.conn, claims)
    assert {r["status"] for r in rows(approved).values()} == {"delivered"}
    assert len(claims.postings()) == 2


def test_503_is_retried_with_backoff(approved, claims):
    claims.set_fault("error_503", 1)
    outbox.dispatch_due(approved.conn, claims)
    r = rows(approved)
    assert sorted(x["status"] for x in r.values()) == ["delivered", "retry"]
    outbox.dispatch_due(approved.conn, claims)  # not yet due
    assert sorted(x["status"] for x in rows(approved).values()) == ["delivered", "retry"]
    outbox.dispatch_due(approved.conn, claims, now=later(5))
    assert {x["status"] for x in rows(approved).values()} == {"delivered"}
    assert len(claims.postings()) == 2


def test_lost_response_does_not_create_a_duplicate(approved, claims):
    claims.set_fault("lose_response", 2)
    outbox.dispatch_due(approved.conn, claims)
    assert len(claims.postings()) == 2  # both were recorded downstream...
    assert {x["status"] for x in rows(approved).values()} == {"retry"}  # ...but the gateway never heard back
    outbox.dispatch_due(approved.conn, claims, now=later(5))
    r = rows(approved).values()
    assert {x["status"] for x in r} == {"delivered"}
    assert all('"idempotent_replay": true' in x["receipt"] for x in r)
    assert len(claims.postings()) == 2  # still exactly one posting each


def test_timeout_then_replay(approved, claims, sim):
    claims.http.timeout = 0.1
    claims.set_fault("timeout", 1)
    outbox.dispatch_due(approved.conn, claims)
    claims.http.timeout = 5
    outbox.dispatch_due(approved.conn, claims, now=later(5))
    assert {x["status"] for x in rows(approved).values()} == {"delivered"}
    assert len(claims.postings()) == 2


def test_dead_letter_after_max_attempts_and_requeue(approved, claims):
    claims.set_fault("error_503", 10)
    t = datetime.now(UTC)
    for i in range(outbox.MAX_ATTEMPTS):
        outbox.dispatch_due(approved.conn, claims, now=t + timedelta(seconds=120 * i))
    dead = [x for x in rows(approved).values() if x["status"] == "dead"]
    assert dead and dead[0]["attempts"] == outbox.MAX_ATTEMPTS
    claims.set_fault(None)
    for d in dead:
        assert outbox.requeue(approved.conn, d["id"], "a.rivera")
    assert not outbox.requeue(approved.conn, dead[0]["id"], "a.rivera")  # only dead items can be re-queued
    outbox.dispatch_due(approved.conn, claims, now=later(600))
    assert {x["status"] for x in rows(approved).values()} == {"delivered"}


def test_reused_key_with_different_body_is_refused(approved, claims):
    outbox.dispatch_due(approved.conn, claims)
    r = list(rows(approved).values())[0]
    from cig.integration.claims_client import PermanentError
    with pytest.raises(PermanentError, match="409"):
        claims.post(r["claim_number"], r["idempotency_key"], '{"tampered": true}')


def test_backoff_schedule():
    assert [outbox.backoff(n) for n in range(1, 8)] == [2, 4, 8, 16, 32, 60, 60]
