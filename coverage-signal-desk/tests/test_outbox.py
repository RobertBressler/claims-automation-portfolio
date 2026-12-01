import json
from datetime import datetime, timedelta, timezone

from coverage_desk import db, outbox

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)


class FlakyCRM:
    def __init__(self, failures=0):
        self.failures, self.delivered = failures, []

    def upsert(self, kind, key, payload):
        if self.failures:
            self.failures -= 1
            raise ConnectionError("crm unavailable")
        self.delivered.append(key)


def _enqueue(conn, key="k1"):
    with db.tx(conn):
        outbox.enqueue(conn, kind="t", key=key, payload={"a": 1})
    conn.execute("UPDATE crm_outbox SET next_attempt_at = ?", ((NOW - timedelta(seconds=1)).isoformat(),))


def test_enqueue_is_idempotent(conn):
    _enqueue(conn)
    _enqueue(conn)
    assert conn.execute("SELECT count(*) FROM crm_outbox").fetchone()[0] == 1


def test_delivery_marks_sent(conn):
    _enqueue(conn)
    crm = FlakyCRM()
    assert outbox.drain(conn, crm, now=NOW) == {"sent": 1, "retry": 0, "dead": 0}
    assert crm.delivered == ["k1"]
    assert outbox.drain(conn, crm, now=NOW)["sent"] == 0          # nothing re-sent


def test_failure_backs_off_exponentially(conn):
    _enqueue(conn)
    assert outbox.drain(conn, FlakyCRM(failures=1), now=NOW)["retry"] == 1
    row = conn.execute("SELECT * FROM crm_outbox").fetchone()
    assert row["attempts"] == 1 and "ConnectionError" in row["last_error"]
    assert row["next_attempt_at"] == (NOW + timedelta(seconds=60)).isoformat()
    assert outbox.drain(conn, FlakyCRM(), now=NOW)["sent"] == 0    # not due yet
    assert outbox.drain(conn, FlakyCRM(), now=NOW + timedelta(seconds=61))["sent"] == 1


def test_dead_letter_after_max_attempts(conn):
    _enqueue(conn)
    crm, t = FlakyCRM(failures=99), NOW
    for _ in range(outbox.MAX_ATTEMPTS):
        outbox.drain(conn, crm, now=t)
        t += timedelta(days=1)
    row = conn.execute("SELECT status, attempts FROM crm_outbox").fetchone()
    assert tuple(row) == ("DEAD", outbox.MAX_ATTEMPTS)


def test_jsonl_crm_deduplicates_on_idempotency_key(tmp_path):
    crm = outbox.JsonlCRM(tmp_path / "crm.jsonl")
    crm.upsert("t", "k1", {"a": 1})
    crm.upsert("t", "k1", {"a": 1})
    lines = (tmp_path / "crm.jsonl").read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["idempotency_key"] == "k1"
