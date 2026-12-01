import re

from conftest import sign_in

from cig import audit


def test_audit_chain_detects_tampering(gateway):
    gateway.ingest_samples()
    ok, _ = audit.verify_chain(gateway.conn)
    assert ok
    gateway.conn.execute("UPDATE audit_log SET actor='someone-else' WHERE seq=3")
    ok, bad = audit.verify_chain(gateway.conn)
    assert not ok and bad == 3


def test_pages_render_and_actions_require_sign_in(web):
    app, client = web
    assert client.get("/").status_code == 200
    r = client.post("/demo/load-samples", data={"csrf": "x"}, headers={"accept": "application/json"})
    assert r.status_code == 401
    csrf = sign_in(client)
    bad = client.post("/demo/load-samples", data={"csrf": "forged"}, headers={"accept": "application/json"})
    assert bad.status_code == 403
    assert client.post("/demo/load-samples", data={"csrf": csrf}).status_code == 200
    gw = app.state.gw
    while not app.state.jobs.empty():
        gw.process(app.state.jobs.get())
    for doc in ["c1-froi", "c3-bill-dup", "c5-bill-injection", "x-garbled"]:
        page = client.get(f"/documents/{doc}")
        assert page.status_code == 200 and "Exceptions" in page.text
    assert "<mark" in client.get("/documents/c5-bill-injection").text
    for path in ["/transactions", "/audit", "/reference?q=duplicate+bill", "/?view=queue"]:
        assert client.get(path).status_code == 200
    assert "CHM-4.1" in client.get("/reference?q=duplicate+bill").text


def test_end_to_end_approval_through_the_ui(web):
    app, client = web
    csrf = sign_in(client)
    client.post("/demo/load-samples", data={"csrf": csrf})
    gw = app.state.gw
    while not app.state.jobs.empty():
        gw.process(app.state.jobs.get())
    page = client.get("/documents/c1-froi").text
    wid = re.search(r"/work-items/(\d+)/decide", page).group(1)
    version = re.search(r'name="version" value="(\d+)"', page).group(1)
    r = client.post(f"/work-items/{wid}/decide", data={"csrf": csrf, "version": version, "decision": "approve"})
    assert r.status_code == 200 and "posting queued" in r.text
    from cig.integration import outbox
    outbox.dispatch_due(gw.conn, app.state.claims)
    assert "delivered" in client.get("/transactions").text
