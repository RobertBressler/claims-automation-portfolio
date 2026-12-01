"""Deterministic MOCK provider - not a language model.

It reads labelled lines ("Date of Injury: 03/14/2026") with regular expressions and returns
JSON in exactly the same shape the real model must produce, so the rest of the pipeline can
be tested and demonstrated without credentials or a model download. It does not understand
narrative text, so it misses things a model would find; the evaluation report shows the
difference. The UI labels every result produced this way as MOCK.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .base import LLMResult

DOC_RE = re.compile(r"<document[^>]*>\n?(.*?)\n?</document[^>]*>", re.S)


def _line_value(text: str, labels: list[str]) -> tuple[str, str] | None:
    for label in labels:
        m = re.search(rf"(?im)^[^\n]*?\b{label}(?:[ \t]*[:#]|(?<=\?))[ \t]*(?P<v>[^\n]*)$", text)
        if m:
            v = re.split(r"\s{2,}", m.group("v").strip())[0].strip()
            if v and not re.fullmatch(r"[:\-_. ]*", v):
                line = m.group(0).strip()
                return v, line
    return None


def _ev(found: tuple[str, str] | None, transform=None) -> dict | None:
    if not found:
        return None
    value, line = found
    if transform:
        value = transform(value)
        if not value:
            return None
    return {"value": value, "evidence": line[:200]}


def _first_date(v: str) -> str | None:
    m = re.search(r"\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2}, \d{4}", v)
    return m.group(0) if m else None


def _amount(v: str) -> str | None:
    m = re.search(r"\$?\d[\d,]*\.\d{2}", v)
    return m.group(0) if m else None


def _classify(text: str) -> str:
    t = text.lower()
    if re.search(r"^\s*(dear|good (morning|afternoon)|hello)\b", t, re.M) and re.search(r"\b(sincerely|regards)\b", t):
        return "correspondence"
    if "first report of injury" in t:
        return "first_report_of_injury"
    if "wage statement" in t:
        return "wage_statement"
    if "work status" in t:
        return "work_status_report"
    if re.search(r"\b(cpt|itemized|invoice|statement|charges?|balance due)\b", t) and re.search(r"\b(?:\d{5}|[a-z]\d{4})\b", t):
        return "medical_bill"
    if re.search(r"\b(dear|sincerely|regards|re:)\b", t):
        return "correspondence"
    return "unknown"


LINE_ITEM = re.compile(
    r"(?m)^\s*(?:\d+\s+)?(?P<dos>\d{2}/\d{2}/\d{4})\s+(?P<cpt>[A-Z0-9]\d{4})\s+.*?\s(?P<units>\d+)\s+(?P<charge>\$[\d,]+\.\d{2})\s*$")
WAGE_ROW = re.compile(r"(?m)^\s*(?:\d{2}/\d{2}/\d{4}(?:\s+[\d.]+)?|Weeks? [\d-]+:)\s+(?P<amt>\$[\d,]+\.\d{2})\s*$")


def heuristic_extract(text: str) -> dict[str, Any]:
    doc_type = _classify(text)
    out: dict[str, Any] = {k: None for k in [
        "claim_number", "claimant_name", "claimant_ssn_last4", "employer_name", "date_of_injury", "injury_description",
        "body_part", "date_employer_notified", "provider_name", "provider_npi", "date_of_service", "invoice_number",
        "total_charge", "average_weekly_wage", "gross_wages", "weeks_in_period", "work_status", "restrictions",
        "effective_date", "next_evaluation_date"]}
    out.update(document_type=doc_type, line_items=[], wage_period_amounts=[], missing_information=[])
    if doc_type == "unknown":
        return out

    m = re.search(r"WC-\d{4}-\d{6}", text)
    if m:
        line = next(ln for ln in text.splitlines() if m.group(0) in ln).strip()
        out["claim_number"] = {"value": m.group(0), "evidence": line[:200]}
    out["claimant_name"] = _ev(_line_value(text, ["Employee Name", "Employee", "Patient"]))
    out["claimant_ssn_last4"] = _ev(_line_value(text, ["SSN", "Patient SSN"]),
                                    lambda v: v if re.search(r"\d{4}", v) else None)
    out["employer_name"] = _ev(_line_value(text, ["Employer Name", "Employer"]))
    out["date_of_injury"] = _ev(_line_value(text, ["Date of Injury", "Injury date"]), _first_date)
    out["injury_description"] = _ev(_line_value(text, ["Description of Injury", r"How did the injury occur\?"]))
    out["body_part"] = _ev(_line_value(text, ["Part of Body Injured", "Body part"]))
    out["date_employer_notified"] = _ev(_line_value(text, ["Date Employer Notified", "Employer notified"]), _first_date)
    out["provider_name"] = _ev(_line_value(text, ["Billing Provider", "Provider"]))
    npi = re.search(r"NPI[^\d\n]{0,12}(\d{10})\b", text)
    if npi:
        line = next(ln for ln in text.splitlines() if npi.group(1) in ln).strip()
        out["provider_npi"] = {"value": npi.group(1), "evidence": line[:200]}
    out["date_of_service"] = _ev(_line_value(text, ["Date of Visit", "Visit date", "Exam date"]), _first_date)
    out["invoice_number"] = _ev(_line_value(text, ["Invoice No", "Invoice", "Statement #"]))
    out["total_charge"] = _ev(_line_value(text, ["Total Charges", "TOTAL", "Invoice total"]), _amount)
    out["average_weekly_wage"] = _ev(_line_value(text, ["Average Weekly Wage"]), _amount)
    out["gross_wages"] = _ev(_line_value(text, [r"Total Gross Wages(?: \(\d+ weeks\))?"]), _amount)
    weeks = _line_value(text, ["Number of Weeks"])
    out["weeks_in_period"] = _ev(weeks)
    out["work_status"] = _ev(_line_value(text, ["Work Status", "Status"]))
    out["restrictions"] = _ev(_line_value(text, ["Restrictions"]))
    out["effective_date"] = _ev(_line_value(text, ["Restrictions effective", "Effective"]), _first_date)
    out["next_evaluation_date"] = _ev(_line_value(text, ["Next evaluation", "Return visit"]), _first_date)

    for li in LINE_ITEM.finditer(text):
        out["line_items"].append({"cpt": li["cpt"], "date_of_service": li["dos"], "units": li["units"],
                                  "charge": li["charge"], "evidence": li.group(0).strip()})
    if out["line_items"] and not out["date_of_service"]:
        first = out["line_items"][0]
        out["date_of_service"] = {"value": first["date_of_service"], "evidence": first["evidence"]}
    if doc_type == "wage_statement":
        for w in WAGE_ROW.finditer(text):
            out["wage_period_amounts"].append({"value": w["amt"], "evidence": w.group(0).strip()})
    return out


class MockProvider:
    name = "mock"
    model = "mock-heuristic (not a language model)"
    is_live = False
    is_remote = False

    def generate(self, system: str, user: str, schema: dict[str, Any]) -> LLMResult:
        t0 = time.monotonic()
        m = DOC_RE.search(user)
        text = m.group(1) if m else user
        result = heuristic_extract(text)
        return LLMResult(text=json.dumps(result), model=self.model, latency_ms=int((time.monotonic() - t0) * 1000),
                         meta={"mock": True})


class ScriptedProvider:
    """Test double that returns pre-written responses in order (used to test failure handling)."""

    name = "scripted"
    model = "scripted-test-double"
    is_live = False
    is_remote = False

    def __init__(self, responses: list[str | Exception]):
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def generate(self, system: str, user: str, schema: dict[str, Any]) -> LLMResult:
        self.calls.append((system, user))
        item = self.responses.pop(0) if self.responses else "{}"
        if isinstance(item, Exception):
            raise item
        return LLMResult(text=item, model=self.model, latency_ms=0)
