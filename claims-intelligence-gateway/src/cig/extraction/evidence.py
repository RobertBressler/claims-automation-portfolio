"""Evidence verification and normalisation.

A value is accepted for review only if (1) its evidence quote is found in the document the
model was given and (2) the value can be read from that quote. Otherwise the value is marked
`unsupported` and withheld: the reviewer sees what the model claimed, but nothing is
pre-filled from it. This is the main defence against fabricated values.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .. import normalize as N
from ..models import FieldResult, LineItem, ModelExtraction, NormalizedExtraction

DATE_FIELDS = {"date_of_injury", "date_employer_notified", "date_of_service", "effective_date", "next_evaluation_date"}
MONEY_FIELDS = {"total_charge", "average_weekly_wage", "gross_wages"}
ID_FIELDS = {"claim_number", "provider_npi", "invoice_number", "claimant_ssn_last4"}
TEXT_FIELDS = {"claimant_name", "employer_name", "injury_description", "body_part", "provider_name", "restrictions"}


_TOKEN = re.compile(r"[A-Za-z0-9]+")


def find_span(document: str, quote: str | None) -> tuple[int, int] | None:
    """Locate `quote` in `document` as a contiguous run of words and numbers.

    Case, whitespace, punctuation and dot leaders are ignored, so "Total: $1,050.00" matches
    "TOTAL:   $1,050.00". Every word of the quote must appear, in order, with nothing in
    between - a paraphrase or an invented quote does not match.
    """
    if not quote:
        return None
    q = [t.lower() for t in _TOKEN.findall(quote)]
    if not q:
        return None
    doc = [(m.group(0).lower(), m.start(), m.end()) for m in _TOKEN.finditer(document)]
    n = len(q)
    for i in range(len(doc) - n + 1):
        if doc[i][0] == q[0] and all(doc[i + k][0] == q[k] for k in range(1, n)):
            return doc[i][1], doc[i + n - 1][2]
    return None


def _normalize(name: str, raw: str):
    if name in DATE_FIELDS:
        d = N.parse_date(raw)
        return d.isoformat() if d else None
    if name in MONEY_FIELDS:
        return N.fmt_amount(N.parse_amount(raw))
    if name == "claim_number":
        return N.claim_number(raw)
    if name == "provider_npi":
        return N.npi(raw)
    if name == "claimant_ssn_last4":
        return N.ssn_last4(raw)
    if name == "invoice_number":
        return raw.strip() or None
    if name == "weeks_in_period":
        return N.integer(raw)
    if name == "work_status":
        return N.work_status(raw)
    return re.sub(r"\s+", " ", raw).strip() or None


DATE_KEYWORDS = {
    "date_of_injury": r"injur|\bdoi\b|accident|incident",
    "date_employer_notified": r"notif|reported",
    "date_of_service": r"service|\bdos\b|visit|exam|seen",
    "effective_date": r"effective|starting|beginning",
    "next_evaluation_date": r"next|return|re-?eval|follow",
}


def _date_for_field(name: str, evidence: str) -> set[str]:
    """Dates in the quote that can belong to this field.

    One distinct date: that date. Several: only the first date after the field's keyword, so a
    quote like "Effective 05/20/2026 through next visit on 06/17/2026" cannot be used to
    support the wrong date in the wrong field.
    """
    dates = {d.isoformat() for d in N.find_dates(evidence)}
    if len(dates) <= 1:
        return dates
    kw = DATE_KEYWORDS.get(name)
    if not kw:
        return set()
    out = set()
    for m in re.finditer(kw, evidence, re.I):
        after = N.find_dates(evidence[m.end():])
        if after:
            out.add(after[0].isoformat())
    return out


def _value_in_evidence(name: str, raw: str, value, evidence: str) -> bool:
    if name in DATE_FIELDS:
        return value in _date_for_field(name, evidence)
    if name in MONEY_FIELDS:
        return Decimal(value) in N.find_amounts(evidence)
    if name in ID_FIELDS:
        key = N.alnum(raw) if name != "claimant_ssn_last4" else str(value)
        return bool(key) and key in N.alnum(evidence)
    if name == "weeks_in_period":
        return str(value) in re.findall(r"\d+", evidence)
    if name == "work_status":
        return N.work_status(evidence) == value
    # free text: most of the value's words must be in the quote
    vt, et = N.token_set(raw), N.token_set(evidence)
    return bool(vt) and len(vt & et) / len(vt) >= 0.6


def verify_field(name: str, item, document: str) -> FieldResult:
    if item is None:
        return FieldResult(name=name, status="absent")
    raw, evidence = item.value, item.evidence
    span = find_span(document, evidence)
    if span is None:
        return FieldResult(name=name, raw=raw, evidence=evidence, status="unsupported",
                           note="evidence quote not found in the document")
    value = _normalize(name, raw)
    if value is None:
        return FieldResult(name=name, raw=raw, evidence=evidence, span=span, status="unsupported",
                           note="value could not be read as a valid " + name.replace("_", " "))
    quote = document[span[0]:span[1]]
    if name not in TEXT_FIELDS and set(N.words(quote)) <= set(N.words(raw)):
        return FieldResult(name=name, raw=raw, evidence=evidence, span=span, status="unsupported",
                           note="the quote is only the value itself, with no label or context to show what it is")
    if not _value_in_evidence(name, raw, value, quote):
        note = "value does not appear in the quoted evidence"
        if name in DATE_FIELDS and len({d for d in N.find_dates(quote)}) > 1:
            note = "the quote contains several dates and does not show which one is the " + name.replace("_", " ")
        return FieldResult(name=name, raw=raw, evidence=evidence, span=span, status="unsupported", note=note)
    return FieldResult(name=name, raw=raw, value=value, evidence=evidence, span=span, status="supported")


def verify_line_item(li, document: str) -> LineItem:
    span = find_span(document, li.evidence)
    out = LineItem(cpt=(li.cpt or "").strip().upper() or None, evidence=li.evidence, span=span)
    d = N.parse_date(li.date_of_service)
    out.date_of_service = d.isoformat() if d else None
    out.units = N.integer(li.units) if li.units else None
    out.charge = N.fmt_amount(N.parse_amount(li.charge))
    if span is None:
        out.status, out.note = "unsupported", "billing line not found in the document"
        return out
    quote = document[span[0]:span[1]]
    problems = []
    if out.cpt and out.cpt not in quote.upper():
        problems.append("code")
    if out.charge and Decimal(out.charge) not in N.find_amounts(quote):
        problems.append("charge")
    if out.date_of_service and out.date_of_service not in {x.isoformat() for x in N.find_dates(quote)}:
        # resubmissions list the date once above the lines; accept a date stated anywhere in the document
        if out.date_of_service not in {x.isoformat() for x in N.find_dates(document)}:
            problems.append("date")
    if problems:
        out.status, out.note = "unsupported", "not supported by the quoted line: " + ", ".join(problems)
    return out


def verify(extraction: ModelExtraction, document: str) -> NormalizedExtraction:
    out = NormalizedExtraction(document_type=extraction.document_type)
    for name in N_FIELDS:
        out.fields[name] = verify_field(name, getattr(extraction, name), document)
    out.line_items = [verify_line_item(li, document) for li in extraction.line_items]
    for i, w in enumerate(extraction.wage_period_amounts):
        out.wage_period_amounts.append(verify_field("gross_wages", w, document).model_copy(update={"name": f"period_{i + 1}"}))
    for i, m in enumerate(extraction.missing_information):
        span = find_span(document, m.evidence)
        ok = span is not None and N.text_similarity(m.value, document[span[0]:span[1]]) > 0 or (
            span is not None and len(N.token_set(m.value) & N.token_set(document[span[0]:span[1]])) >= 2)
        out.missing_information.append(FieldResult(
            name=f"missing_{i + 1}", raw=m.value, value=m.value if ok else None, evidence=m.evidence, span=span,
            status="supported" if ok else "unsupported", note=None if ok else "request not found in the document"))
    return out


N_FIELDS = [
    "claim_number", "claimant_name", "claimant_ssn_last4", "employer_name", "date_of_injury", "injury_description",
    "body_part", "date_employer_notified", "provider_name", "provider_npi", "date_of_service", "invoice_number",
    "total_charge", "average_weekly_wage", "gross_wages", "weeks_in_period", "work_status", "restrictions",
    "effective_date", "next_evaluation_date",
]
