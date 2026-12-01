"""Schemas.

`ModelExtraction` is the contract the language model must satisfy. It is deliberately
narrow: values are plain strings copied from the document, each with a verbatim evidence
quote, and there are no fields for actions, approvals, payments or decisions. Unknown keys
are rejected (`extra="forbid"`), so a model cannot smuggle an instruction into the output.

`Field`/`NormalizedExtraction` are what the application derives after deterministic
normalisation and evidence checking.
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DocumentType = Literal[
    "first_report_of_injury", "medical_bill", "wage_statement", "work_status_report", "correspondence", "unknown"
]

STRING_FIELDS = [
    "claim_number", "claimant_name", "claimant_ssn_last4", "employer_name", "date_of_injury", "injury_description",
    "body_part", "date_employer_notified", "provider_name", "provider_npi", "date_of_service", "invoice_number",
    "total_charge", "average_weekly_wage", "gross_wages", "weeks_in_period", "work_status", "restrictions",
    "effective_date", "next_evaluation_date",
]

FIELD_LABELS = {
    "document_type": "Document type", "claim_number": "Claim number", "claimant_name": "Claimant",
    "claimant_ssn_last4": "SSN (last 4)", "employer_name": "Employer", "date_of_injury": "Date of injury",
    "injury_description": "Injury description", "body_part": "Body part", "date_employer_notified": "Employer notified",
    "provider_name": "Provider", "provider_npi": "Provider NPI", "date_of_service": "Date of service",
    "invoice_number": "Invoice number", "total_charge": "Total charge", "average_weekly_wage": "Average weekly wage",
    "gross_wages": "Gross wages", "weeks_in_period": "Weeks in period", "work_status": "Work status",
    "restrictions": "Restrictions", "effective_date": "Effective date", "next_evaluation_date": "Next evaluation",
    "line_items": "Billed lines", "wage_period_amounts": "Pay-period amounts",
    "missing_information": "Information requested / missing",
}

DOC_TYPE_LABELS = {
    "first_report_of_injury": "First report of injury", "medical_bill": "Medical bill",
    "wage_statement": "Wage statement", "work_status_report": "Work status report",
    "correspondence": "Correspondence", "unknown": "Unknown / not a claim document",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidenced(Strict):
    # evidence first: with constrained decoding the model copies the quote before committing to a value
    evidence: str = Field(description="A short verbatim quote (one line, at most ~200 characters) from the document that contains the value.")
    value: str = Field(description="The value exactly as written in the quote.")


class ModelLineItem(Strict):
    evidence: str = Field(description="The billing line copied verbatim")
    cpt: str | None = Field(description="Procedure code as written")
    date_of_service: str | None
    units: str | None
    charge: str | None = Field(description="Charge for the line as written, e.g. $185.00")


class ModelExtraction(Strict):
    document_type: DocumentType
    claim_number: Evidenced | None
    claimant_name: Evidenced | None
    claimant_ssn_last4: Evidenced | None
    employer_name: Evidenced | None
    date_of_injury: Evidenced | None
    injury_description: Evidenced | None
    body_part: Evidenced | None
    date_employer_notified: Evidenced | None
    provider_name: Evidenced | None
    provider_npi: Evidenced | None
    date_of_service: Evidenced | None
    invoice_number: Evidenced | None
    line_items: list[ModelLineItem]
    total_charge: Evidenced | None
    average_weekly_wage: Evidenced | None
    gross_wages: Evidenced | None
    weeks_in_period: Evidenced | None
    wage_period_amounts: list[Evidenced]
    work_status: Evidenced | None
    restrictions: Evidenced | None
    effective_date: Evidenced | None
    next_evaluation_date: Evidenced | None
    missing_information: list[Evidenced]


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


def extraction_json_schema() -> dict[str, Any]:
    """Self-contained JSON Schema (no $ref) usable for constrained decoding by any provider."""
    return _inline_refs(ModelExtraction.model_json_schema())


# ---------------------------------------------------------------------------------------------
# Application-side records
# ---------------------------------------------------------------------------------------------

FieldStatus = Literal["supported", "unsupported", "absent", "corrected"]


class FieldResult(BaseModel):
    """One extracted field after evidence verification and normalisation."""

    name: str
    raw: str | None = None              # what the model returned
    value: Any = None                   # normalised value accepted for review (None if unsupported)
    evidence: str | None = None
    span: tuple[int, int] | None = None  # character span of the evidence in the (masked) document
    status: FieldStatus = "absent"
    note: str | None = None


class LineItem(BaseModel):
    cpt: str | None = None
    date_of_service: str | None = None
    units: int | None = None
    charge: str | None = None
    evidence: str | None = None
    span: tuple[int, int] | None = None
    status: FieldStatus = "supported"
    note: str | None = None


class NormalizedExtraction(BaseModel):
    document_type: str = "unknown"
    fields: dict[str, FieldResult] = {}
    line_items: list[LineItem] = []
    wage_period_amounts: list[FieldResult] = []
    missing_information: list[FieldResult] = []

    def value(self, name: str) -> Any:
        f = self.fields.get(name)
        return f.value if f else None


Severity = Literal["blocking", "warning"]


class ValidationIssue(BaseModel):
    code: str
    severity: Severity
    message: str
    field: str | None = None
    citation: str | None = None        # reference section id, e.g. CHM-4.1
    citation_text: str | None = None
