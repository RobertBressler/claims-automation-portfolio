import sqlite3
import threading

import pytest

from coverage_desk import cohort, db, ledger
from tests.conftest import DEMO_DAY


@pytest.fixture
def first(loaded, cfg):
    return cohort.build(loaded, DEMO_DAY, cfg).entries[0]


def _claim(conn, item, by="desk-1", day=DEMO_DAY):
    return ledger.claim_initial(conn, canonical_id=item.canonical_id, work_item_id=item.work_item_id,
                                cohort_date=day, claimed_by=by)


def test_claim_releases_the_number_and_consumes_the_business(loaded, first):
    a = _claim(loaded, first)
    assert a["phone_e164"] == first.phone
    status = loaded.execute("SELECT status FROM canonical_business WHERE id = ?", (first.canonical_id,)).fetchone()[0]
    assert status == "CONSUMED"
    assert loaded.execute("SELECT count(*) FROM crm_outbox WHERE kind = 'contact_claimed'").fetchone()[0] == 1


def test_second_claim_is_shown_the_winner(loaded, first):
    winner = _claim(loaded, first, "desk-1")
    with pytest.raises(ledger.AlreadyClaimed) as exc:
        _claim(loaded, first, "desk-2")
    assert exc.value.winner["id"] == winner["id"] and exc.value.winner["claimed_by"] == "desk-1"


def test_concurrent_claims_have_exactly_one_winner(loaded, first, tmp_path):
    path = loaded.execute("PRAGMA database_list").fetchone()["file"]
    results, barrier = [], threading.Barrier(8)

    def worker(n):
        c = db.connect(path)
        barrier.wait()
        try:
            results.append(("won", _claim(c, first, f"desk-{n}")["id"]))
        except ledger.AlreadyClaimed as exc:
            results.append(("lost", exc.winner["id"]))
        finally:
            c.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    won = [r for r in results if r[0] == "won"]
    assert len(won) == 1 and len(results) == 8
    assert {r[1] for r in results} == {won[0][1]}            # every loser was shown the same winner
    assert loaded.execute("SELECT count(*) FROM contact_attempt").fetchone()[0] == 1


def test_claim_outside_the_cohort_is_refused(loaded, first):
    with pytest.raises(ledger.ClaimRefused, match="not in the"):
        _claim(loaded, first, day=DEMO_DAY.replace(day=1))


def test_suppressed_phone_cannot_be_claimed(loaded, first):
    with db.tx(loaded):
        ledger.suppress(loaded, phone=first.phone, reason="t", source="t")
    with pytest.raises(ledger.ClaimRefused, match="do-not-contact"):
        _claim(loaded, first)


def test_do_not_contact_outcome_suppresses_for_good(loaded, first):
    a = _claim(loaded, first)
    ledger.complete(loaded, a["id"], "DO_NOT_CONTACT")
    row = loaded.execute("SELECT status FROM canonical_business WHERE id = ?", (first.canonical_id,)).fetchone()
    assert row[0] == "SUPPRESSED"
    assert loaded.execute("SELECT 1 FROM suppression WHERE kind = 'phone' AND value = ?", (first.phone,)).fetchone()


def test_outcome_is_recorded_once_and_validated(loaded, first):
    a = _claim(loaded, first)
    with pytest.raises(ValueError):
        ledger.complete(loaded, a["id"], "MAYBE")
    ledger.complete(loaded, a["id"], "VOICEMAIL")
    with pytest.raises(sqlite3.IntegrityError):
        ledger.complete(loaded, a["id"], "QUOTE_REQUESTED")
    assert ledger.counts(loaded) == {"VOICEMAIL": 1}
