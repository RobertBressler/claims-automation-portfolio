"""Workers' compensation proof-of-coverage and exemption filings (synthetic).

Policies and exemptions are facts about an employer, not prospects: they are
matched to an existing business and never create one.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Iterator

from ..models import AdapterReport, CoverageRecord


def _iso(value: str | None) -> str | None:
    value = (value or "").strip()
    return date.fromisoformat(value).isoformat() if value else None


def parse_policies(path: Path, report: AdapterReport) -> Iterator[CoverageRecord]:
    with path.open(newline="", encoding="utf-8") as fh:
        for n, row in enumerate(csv.DictReader(fh), start=2):
            report.rows += 1
            try:
                eff, exp = _iso(row["effective_date"]), _iso(row["expiration_date"])
                cancel = _iso(row.get("cancellation_date"))
            except (KeyError, ValueError):
                report.reject("unparseable_date")
                continue
            if not eff or not exp or exp <= eff:
                report.reject("invalid_term")
                continue
            report.kept += 1
            yield CoverageRecord(
                kind="POLICY", reference=row["policy_number"].strip(),
                employer_name=row["employer_name"].strip(), carrier=row.get("carrier"),
                effective_date=eff, expiration_date=exp, cancellation_date=cancel,
                fein=row.get("fein"), entity_id=(row.get("entity_id") or "").strip() or None,
                phone=row.get("phone"), street=row.get("street"), city=row.get("city"),
                postal=row.get("postal"), row_number=n, payload=row,
            )


def parse_exemptions(path: Path, report: AdapterReport) -> Iterator[CoverageRecord]:
    with path.open(newline="", encoding="utf-8") as fh:
        for n, row in enumerate(csv.DictReader(fh), start=2):
            report.rows += 1
            if (row.get("exemption_type") or "").strip().lower() != "construction_officer":
                report.reject("exemption_type_not_handled")
                continue
            try:
                eff, exp = _iso(row["effective_date"]), _iso(row["expiration_date"])
                revoked = _iso(row.get("revoked_date"))
            except (KeyError, ValueError):
                report.reject("unparseable_date")
                continue
            if not eff or not exp or exp <= eff:
                report.reject("invalid_term")
                continue
            report.kept += 1
            yield CoverageRecord(
                kind="EXEMPTION", reference=row["certificate_no"].strip(),
                employer_name=row["entity_name"].strip(), effective_date=eff,
                expiration_date=exp, cancellation_date=revoked,
                entity_id=(row.get("entity_id") or "").strip() or None,
                row_number=n, payload=row,
            )
