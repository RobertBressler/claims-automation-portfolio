from coverage_desk import db, identity
from coverage_desk.models import CoverageRecord
from tests.conftest import add_business, event


def _status(conn, cid):
    return conn.execute("SELECT status FROM canonical_business WHERE id = ?", (cid,)).fetchone()[0]


def test_strong_key_is_identity_even_with_new_phone(conn):
    a = add_business(conn, event(license_no="PC1", entity_id="NB-E1"))
    b = add_business(conn, event(license_type="MC", license_no="MC1", trade="hvac", entity_id="NB-E1",
                                 phone="(305) 555-0177", street="9 Other Rd"))
    assert a == b
    phones = {r[0] for r in conn.execute("SELECT value FROM canonical_alias WHERE kind = 'phone'")}
    assert phones == {"+12015550150", "+13055550177"}        # old phone kept: aliases only grow


def test_phone_alone_attaches(conn):
    a = add_business(conn, event(license_no="PC1"))
    b = add_business(conn, event(license_no="EC1", license_type="EC", trade="electrical",
                                 legal_name="Totally Different LLC", street="77 Mill Ln"))
    assert a == b


def test_name_alone_never_merges(conn):
    a = add_business(conn, event(license_no="PC1"))
    b = add_business(conn, event(license_no="PC2", phone="(305) 555-0177", street="9 Other Rd"))
    assert a != b       # same name and town, nothing else in common: two businesses


def test_name_plus_dba_together_confirm(conn):
    a = add_business(conn, event(license_no="PC1", dba="Quick Drain"))
    b = add_business(conn, event(license_no="PC2", dba="Quick Drain", phone="(305) 555-0177", street="9 Other Rd"))
    assert a == b


def test_conflicting_record_is_held_never_merged(conn):
    a = add_business(conn, event(license_no="PC1"))
    b = add_business(conn, event(license_no="PC2", legal_name="Other LLC", phone="(305) 555-0177",
                                 street="9 Other Rd"))
    conflict = event(license_no="EC9", license_type="EC", trade="electrical", legal_name="Third LLC",
                     phone="(201) 555-0150", street="9 Other Rd")            # A's phone, B's address
    assert add_business(conn, conflict) is None
    review = conn.execute("SELECT * FROM identity_review").fetchone()
    assert review["status"] == "OPEN"
    assert _status(conn, a) == _status(conn, b) == "REVIEW_HOLD"
    held = conn.execute("SELECT canonical_id, pending_review_id FROM regulatory_event WHERE license_no = 'EC9'").fetchone()
    assert held["canonical_id"] is None and held["pending_review_id"] == review["id"]

    with db.tx(conn):
        identity.resolve_review(conn, review["id"], a, conflict)
    assert _status(conn, a) == _status(conn, b) == "ACTIVE"
    assert conn.execute("SELECT canonical_id FROM regulatory_event WHERE license_no = 'EC9'").fetchone()[0] == a


def test_coverage_records_never_create_businesses(conn):
    rec = CoverageRecord(kind="POLICY", reference="WC-1", employer_name="Nobody LLC",
                         effective_date="2026-01-01", expiration_date="2027-01-01", city="Harlow")
    with db.tx(conn):
        res = identity.resolve(conn, rec, source="t", create=False)
    assert res.action == "UNMATCHED"
    assert conn.execute("SELECT count(*) FROM canonical_business").fetchone()[0] == 0
