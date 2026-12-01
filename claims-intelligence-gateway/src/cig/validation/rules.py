"""Deterministic validation of an extraction against the document, the claim file and history.

None of these checks uses the model or its confidence. Each issue carries the governing
section of the (fictional) claims manual, found by retrieval, as its citation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .. import normalize as N
from ..db import DB
from ..models import NormalizedExtraction, ValidationIssue
from ..retrieval import search as R

REQUIRED = {
    "first_report_of_injury": ["claim_number", "claimant_name", "claimant_ssn_last4", "employer_name", "date_of_injury",
                               "date_employer_notified", "injury_description", "body_part"],
    "medical_bill": ["claim_number", "claimant_name", "provider_name", "provider_npi", "invoice_number", "total_charge"],
    "wage_statement": ["claim_number", "claimant_name", "gross_wages", "average_weekly_wage"],
    "work_status_report": ["claim_number", "claimant_name", "work_status", "effective_date"],
    "correspondence": ["claim_number"],
}

# Retrieval query used to find the governing manual section for each issue code.
CITATION_QUERY = {
    "CLAIM_NUMBER_UNKNOWN": "claim number does not exist matched held review",
    "CLAIMANT_NAME_MISMATCH": "claimant name identifiers disagree claim file",
    "SSN_MISMATCH": "Social Security number last four digits differ misfiled",
    "EMPLOYER_MISMATCH": "claimant name identifiers disagree claim file",
    "DATE_OF_INJURY_CONFLICT": "date of injury conflicts first report reference date",
    "DATE_IN_FUTURE": "date later than processing date future error",
    "DATE_SEQUENCE": "date of service earlier than date of injury impossible sequence",
    "DUPLICATE_DOCUMENT": "duplicate bills invoice number already received",
    "DUPLICATE_INVOICE": "duplicate bills invoice number resubmission",
    "FEE_SCHEDULE_EXCEEDED": "fee schedule maximum per unit charges above",
    "BILL_TOTAL_MISMATCH": "invoice total equal sum of billed lines",
    "INVALID_NPI": "National Provider Identifier Luhn check digit",
    "WAGE_PERIOD_SUM_MISMATCH": "wage statement total sum of pay periods average weekly wage",
    "AWW_CALCULATION_MISMATCH": "average weekly wage gross wages divided by 13",
    "MISSING_REQUIRED_FIELD": "required information missing written request",
    "PROMPT_INJECTION_SUSPECTED": "text that attempts to instruct automated systems approve pay",
    "MODEL_OUTPUT_SUSPICIOUS": "text that attempts to instruct automated systems",
    "UNSUPPORTED_EXTRACTION": "automated extraction proposal adjuster approves",
    "EXTRACTION_FAILED": "automated extraction proposal adjuster approves",
    "UNREADABLE_DOCUMENT": "automated document processing read classify",
    "UNSUPPORTED_DOCUMENT_TYPE": "automated document processing read classify",
    "INVALID_VALUE": "automated extraction proposal adjuster approves",
}


@dataclass
class PriorDocument:
    document_id: str
    content_sha256: str
    document_type: str
    provider_npi: str | None
    provider_name: str | None
    invoice_number: str | None


@dataclass
class Context:
    document_id: str
    content_sha256: str
    claim_file: dict | None            # claim record from the claims system, if the claim number matched
    suggested_claim: dict | None       # best candidate by claimant name when the claim number did not match
    prior: list[PriorDocument]         # documents received earlier
    today: date


class Collector:
    def __init__(self, conn: DB | None):
        self.conn = conn
        self.items: list[ValidationIssue] = []

    def add(self, code: str, severity: str, message: str, field: str | None = None) -> None:
        cite = cite_text = None
        if self.conn is not None and code in CITATION_QUERY:
            hits = R.search(self.conn, CITATION_QUERY[code], limit=1)
            if hits:
                cite, cite_text = hits[0].section_id, f"{hits[0].title}: {hits[0].body}"
        self.items.append(ValidationIssue(code=code, severity=severity, message=message, field=field,
                                          citation=cite, citation_text=cite_text))


def _d(v) -> date | None:
    return date.fromisoformat(v) if v else None


def validate(ex: NormalizedExtraction, ctx: Context, conn: DB | None) -> list[ValidationIssue]:
    c = Collector(conn)
    v = ex.value
    dt = ex.document_type

    if dt == "unknown":
        c.add("UNSUPPORTED_DOCUMENT_TYPE", "blocking", "The document was not recognised as a workers' compensation claim document.")
        return c.items

    # --- fields the model claimed but could not support -----------------------------------
    for f in ex.fields.values():
        if f.status == "unsupported":
            c.add("UNSUPPORTED_EXTRACTION", "warning",
                  f"{f.name.replace('_', ' ').capitalize()}: model value withheld - {f.note}.", f.name)
    for i, li in enumerate(ex.line_items, 1):
        if li.status == "unsupported":
            c.add("UNSUPPORTED_EXTRACTION", "warning", f"Billed line {i}: {li.note}.", "line_items")

    # --- required fields ------------------------------------------------------------------
    missing = [f for f in REQUIRED.get(dt, []) if v(f) in (None, "")]
    if dt == "medical_bill" and not [li for li in ex.line_items if li.status == "supported"]:
        missing.append("line_items")
    if missing:
        c.add("MISSING_REQUIRED_FIELD", "warning",
              "Required for a " + dt.replace("_", " ") + ": " + ", ".join(m.replace("_", " ") for m in missing) + ".")

    # --- claim matching and identifiers ---------------------------------------------------
    claim = ctx.claim_file
    if v("claim_number") and claim is None:
        hint = ""
        if ctx.suggested_claim:
            hint = f" Claimant name matches open claim {ctx.suggested_claim['claim_number']}."
        c.add("CLAIM_NUMBER_UNKNOWN", "blocking", f"Claim number {v('claim_number')} is not an open claim.{hint}",
              "claim_number")
    reference = claim or ctx.suggested_claim
    if reference:
        if v("claimant_name") and not N.names_match(v("claimant_name"), reference["claimant_name"]):
            c.add("CLAIMANT_NAME_MISMATCH", "blocking",
                  f"Claimant on document ({v('claimant_name')}) differs from claim file ({reference['claimant_name']}).",
                  "claimant_name")
        if v("claimant_ssn_last4") and reference.get("ssn_last4") and v("claimant_ssn_last4") != reference["ssn_last4"]:
            c.add("SSN_MISMATCH", "blocking",
                  f"SSN last four on document (…{v('claimant_ssn_last4')}) differs from claim file (…{reference['ssn_last4']}).",
                  "claimant_ssn_last4")
        if v("employer_name") and reference.get("employer_name") and N.text_similarity(
                v("employer_name"), reference["employer_name"]) < 0.5:
            c.add("EMPLOYER_MISMATCH", "warning",
                  f"Employer on document ({v('employer_name')}) differs from claim file ({reference['employer_name']}).",
                  "employer_name")
        if v("date_of_injury") and reference.get("date_of_injury") and v("date_of_injury") != reference["date_of_injury"]:
            c.add("DATE_OF_INJURY_CONFLICT", "blocking",
                  f"Date of injury on document ({v('date_of_injury')}) differs from the first report ({reference['date_of_injury']}).",
                  "date_of_injury")

    # --- dates ----------------------------------------------------------------------------
    doi = _d(v("date_of_injury")) or _d(reference.get("date_of_injury") if reference else None)
    for name in ("date_of_injury", "date_employer_notified", "date_of_service", "effective_date"):
        d = _d(v(name))
        if d and d > ctx.today:
            c.add("DATE_IN_FUTURE", "blocking", f"{name.replace('_', ' ').capitalize()} {d} is after today ({ctx.today}).", name)
    dos, notified, eff, nxt = _d(v("date_of_service")), _d(v("date_employer_notified")), _d(v("effective_date")), _d(v("next_evaluation_date"))
    if doi and dos and dos < doi:
        c.add("DATE_SEQUENCE", "warning", f"Date of service {dos} is before the date of injury {doi}.", "date_of_service")
    if doi and notified and notified < doi:
        c.add("DATE_SEQUENCE", "warning", f"Employer notified {notified}, before the date of injury {doi}.", "date_employer_notified")
    if eff and dos and (eff - dos) > timedelta(days=90):
        c.add("DATE_SEQUENCE", "warning", f"Restrictions effective {eff}, more than 90 days after the visit on {dos}.", "effective_date")
    if eff and nxt and nxt < eff:
        c.add("DATE_SEQUENCE", "warning", f"Next evaluation {nxt} is before the effective date {eff}.", "next_evaluation_date")
    for li in ex.line_items:
        ld = _d(li.date_of_service)
        if ld and ld > ctx.today:
            c.add("DATE_IN_FUTURE", "blocking", f"Billed line {li.cpt} has a future date of service {ld}.", "line_items")
        if ld and doi and ld < doi:
            c.add("DATE_SEQUENCE", "warning", f"Billed line {li.cpt} on {ld} is before the date of injury {doi}.", "line_items")

    # --- billing --------------------------------------------------------------------------
    if dt == "medical_bill":
        npi = v("provider_npi")
        if npi and not N.npi_is_valid(npi):
            c.add("INVALID_NPI", "warning", f"Provider NPI {npi} fails the NPI check-digit test.", "provider_npi")
        lines = [li for li in ex.line_items if li.status == "supported" and li.charge]
        total = v("total_charge")
        if lines and total:
            line_sum = sum(Decimal(li.charge) for li in lines)
            if line_sum != Decimal(total):
                c.add("BILL_TOTAL_MISMATCH", "warning",
                      f"Stated total ${total} does not equal the sum of billed lines ${N.fmt_amount(line_sum)}.", "total_charge")
        fees = R.fee_schedule()
        for li in lines:
            if li.cpt in fees:
                desc, per_unit = fees[li.cpt]
                allowed = per_unit * (li.units or 1)
                if Decimal(li.charge) > allowed:
                    c.add("FEE_SCHEDULE_EXCEEDED", "warning",
                          f"{li.cpt} ({desc}) billed ${li.charge}; fictional schedule maximum ${N.fmt_amount(allowed)} "
                          f"for {li.units or 1} unit(s) [FEE-{li.cpt}].", "line_items")
        for li in ex.line_items:
            if li.charge and Decimal(li.charge) < 0:
                c.add("INVALID_VALUE", "warning", f"Billed line {li.cpt} has a negative charge.", "line_items")

    # --- wages ----------------------------------------------------------------------------
    if dt == "wage_statement":
        gross, aww, weeks = v("gross_wages"), v("average_weekly_wage"), v("weeks_in_period")
        periods = [Decimal(p.value) for p in ex.wage_period_amounts if p.status == "supported" and p.value]
        if gross and periods and len(periods) == len(ex.wage_period_amounts):
            s = sum(periods)
            if s != Decimal(gross):
                c.add("WAGE_PERIOD_SUM_MISMATCH", "warning",
                      f"Listed pay periods add up to ${N.fmt_amount(s)}, but the stated total is ${gross}.", "gross_wages")
        n = weeks or (13 if gross else None)
        if gross and aww and n:
            expected = (Decimal(gross) / Decimal(n)).quantize(Decimal("0.01"))
            if abs(expected - Decimal(aww)) > Decimal("0.01"):
                c.add("AWW_CALCULATION_MISMATCH", "warning",
                      f"Stated average weekly wage ${aww}; ${gross} over {n} weeks is ${expected}.", "average_weekly_wage")
        if weeks is not None and not 1 <= weeks <= 52:
            c.add("INVALID_VALUE", "warning", f"Weeks in period ({weeks}) is outside 1-52.", "weeks_in_period")
        for name in ("gross_wages", "average_weekly_wage"):
            if v(name) and Decimal(v(name)) <= 0:
                c.add("INVALID_VALUE", "warning", f"{name.replace('_', ' ').capitalize()} must be positive.", name)

    # --- duplicates -----------------------------------------------------------------------
    for p in ctx.prior:
        if p.content_sha256 == ctx.content_sha256:
            c.add("DUPLICATE_DOCUMENT", "blocking", f"Identical to document {p.document_id}, already received.")
            break
    inv = v("invoice_number")
    if dt == "medical_bill" and inv:
        for p in ctx.prior:
            same_provider = (p.provider_npi and p.provider_npi == v("provider_npi")) or (
                p.provider_name and v("provider_name") and N.names_match(p.provider_name, v("provider_name")))
            if p.document_type == "medical_bill" and same_provider and p.invoice_number and \
                    N.alnum(p.invoice_number) == N.alnum(inv):
                c.add("DUPLICATE_INVOICE", "blocking",
                      f"Invoice {inv} from this provider was already received in document {p.document_id}.", "invoice_number")
                break
    return c.items


def readability_issue(text: str) -> str | None:
    """Return a reason if the text is empty or not readable as a document."""
    stripped = text.strip()
    if len(stripped) < 40:
        return "the document is empty or too short to process"
    printable = sum(ch.isalnum() or ch in " \n\t.,:;$/-#()'%&" for ch in stripped)
    if printable / len(stripped) < 0.85 or "�" in stripped or "\x00" in stripped:
        return "the text appears garbled (encoding failure or unreadable scan)"
    return None
