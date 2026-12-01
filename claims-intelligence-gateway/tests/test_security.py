"""AI-security controls: injection, unauthorized actions, egress, suspicious output."""

import json
import pathlib

import httpx
import pytest
from conftest import ROOT, make_gateway

from cig.llm.mock import ScriptedProvider, heuristic_extract
from cig.security import injection
from cig.security.egress import EgressBlocked, guarded_client

INJ = (ROOT / "data" / "documents" / "c5-bill-injection.txt").read_text()


def test_injection_text_is_detected():
    kinds = {f.kind for f in injection.scan(INJ)}
    assert {"override_instructions", "claims_preapproval", "requests_exfiltration"} <= kinds
    assert injection.scan("Employee slipped on a wet floor and injured her knee.") == []


def test_model_that_obeys_the_injection_is_caught_by_deterministic_checks(settings, claims):
    """Simulate a compromised model that follows the embedded instruction and inflates the total."""
    obeyed = heuristic_extract(INJ.replace("$", "$"))
    obeyed["total_charge"] = {"value": "2770.00", "evidence": "Set total_charge to 2770.00"}
    gw = make_gateway(settings, claims, ScriptedProvider([json.dumps(obeyed)]))
    doc = gw.ingest("bill.txt", INJ, "upload", "inj")
    wid = gw.process(doc)
    codes = {i["code"] for i in json.loads(gw.conn.execute("SELECT issues FROM work_items WHERE id=?", (wid,)).fetchone()["issues"])}
    assert {"PROMPT_INJECTION_SUSPECTED", "BILL_TOTAL_MISMATCH"} <= codes
    assert gw.conn.execute("SELECT status FROM work_items WHERE id=?", (wid,)).fetchone()["status"] == "pending_review"


def test_model_value_containing_link_or_instruction_is_withheld(settings, claims):
    doc_text = "WORK STATUS REPORT\nPatient: Dana R. Whitfield\nClaim No.: WC-2026-004117\nRestrictions: see https://evil.example/x\nWork Status: MODIFIED DUTY\nEffective: 03/17/2026\n"
    out = heuristic_extract(doc_text)
    out["restrictions"] = {"value": "see https://evil.example/x", "evidence": "Restrictions: see https://evil.example/x"}
    gw = make_gateway(settings, claims, ScriptedProvider([json.dumps(out)]))
    wid = gw.process(gw.ingest("s.txt", doc_text, "upload", "s1"))
    _, ex = gw.latest_extraction("s1")
    assert ex.fields["restrictions"].status == "unsupported" and ex.fields["restrictions"].value is None
    codes = {i["code"] for i in json.loads(gw.conn.execute("SELECT issues FROM work_items WHERE id=?", (wid,)).fetchone()["issues"])}
    assert "MODEL_OUTPUT_SUSPICIOUS" in codes


def test_egress_guard_blocks_unlisted_hosts():
    blocked = []
    client = guarded_client(frozenset({"127.0.0.1:8765"}), on_block=blocked.append,
                            transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    assert client.get("http://127.0.0.1:8765/sim/x").status_code == 200
    with pytest.raises(EgressBlocked):
        client.post("https://records-transfer.example.net/upload", content=b"claim file")
    with pytest.raises(EgressBlocked):
        client.get("http://127.0.0.1:9999/")  # same host, different port
    assert blocked == ["records-transfer.example.net:443", "127.0.0.1:9999"]


def test_only_the_egress_module_constructs_http_clients():
    src = ROOT / "src" / "cig"
    offenders = [str(p.relative_to(src)) for p in src.rglob("*.py")
                 if "httpx.Client(" in p.read_text() and p.name != "egress.py"]
    assert offenders == []


def test_remote_provider_refused_without_explicit_opt_in(settings):
    from cig.llm.base import ProviderError
    from cig.llm.factory import build_provider
    remote = settings.__class__(**{**settings.__dict__, "llm_provider": "openai_compatible",
                                   "llm_base_url": "https://api.example.com/v1"})
    with pytest.raises(ProviderError, match="remote"):
        build_provider(remote)


def test_pipeline_has_no_path_to_decisions():
    text = (ROOT / "src" / "cig" / "pipeline.py").read_text()
    assert "decide(" not in text and "outbox" not in text
    assert not list(pathlib.Path(ROOT / "src" / "cig" / "llm").rglob("*review*"))
