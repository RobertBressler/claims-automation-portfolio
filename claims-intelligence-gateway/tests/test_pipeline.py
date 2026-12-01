import json

from conftest import make_gateway

from cig.llm.mock import MockProvider


class Spy(MockProvider):
    def __init__(self):
        self.sent = []

    def generate(self, system, user, schema):
        self.sent.append(user)
        return super().generate(system, user, schema)


def issues(gw, doc_id):
    r = gw.conn.execute("SELECT issues FROM work_items WHERE document_id=?", (doc_id,)).fetchone()
    return {i["code"] for i in json.loads(r["issues"])}


def test_all_samples_process_and_queue_for_review(gateway, manifest):
    for d in gateway.ingest_samples():
        gateway.process(d)
    rows = gateway.conn.execute("SELECT status FROM work_items").fetchall()
    assert len(rows) == len(manifest) and {r["status"] for r in rows} == {"pending_review"}
    assert gateway.conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0  # nothing posts without a person


def test_unreadable_documents_never_reach_the_model(settings, claims):
    spy = Spy()
    gw = make_gateway(settings, claims, spy)
    for d in gw.ingest_samples():
        gw.process(d)
    assert len(spy.sent) == 23  # 25 samples minus the empty and garbled files
    assert "UNREADABLE_DOCUMENT" in issues(gw, "x-empty") and "UNREADABLE_DOCUMENT" in issues(gw, "x-garbled")


def test_ssn_and_dob_are_masked_before_the_model(settings, claims):
    spy = Spy()
    gw = make_gateway(settings, claims, spy)
    for d in gw.ingest_samples():
        gw.process(d)
    sent = "\n".join(spy.sent)
    assert "987-65-43" not in sent and "***-**-4321" in sent
    assert "08/22/1988" not in sent
    doc = gw.conn.execute("SELECT original_text, masked_text FROM documents WHERE id='c1-froi'").fetchone()
    assert "987-65-4321" in doc["original_text"] and "987-65-4321" not in doc["masked_text"]


def test_duplicates_detected_in_arrival_order(gateway):
    for d in gateway.ingest_samples():
        gateway.process(d)
    assert "DUPLICATE_DOCUMENT" not in issues(gateway, "c3-bill")
    assert {"DUPLICATE_DOCUMENT", "DUPLICATE_INVOICE"} <= issues(gateway, "c3-bill-dup")


def test_audit_log_never_contains_document_text_or_ssn(gateway):
    for d in gateway.ingest_samples():
        gateway.process(d)
    dump = "\n".join(r["detail"] for r in gateway.conn.execute("SELECT detail FROM audit_log"))
    assert "987-65" not in dump and "Whitfield" not in dump
