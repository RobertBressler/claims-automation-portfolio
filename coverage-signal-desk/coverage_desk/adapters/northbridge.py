"""Northbridge (fictional) licensing board: publishes a real original issue date.

Source traps this adapter encodes (each one has a test):
* ``effective_date`` does NOT advance on renewal - the expiration moves out a
  term at a time. A launch is therefore a FIRST TERM:
  ``expiration - effective <= first_term_max_days``. A renewal cannot look new.
* Status is compared as an exact lowercased string. ``REINSTATED`` is a
  reinstatement, not a launch; a substring match would read "NOT ACTIVE" as active.
* Only BUSINESS rows are read. Individual journeymen and pending APPLICANTS
  are never callable - calling a journeyman about the company's coverage is
  calling the wrong person.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Iterator

from ..models import AdapterReport, LicenseEvent

CODE = "NB"


def parse(path: Path, cfg, report: AdapterReport) -> Iterator[LicenseEvent]:
    j = cfg.jurisdiction(CODE)
    lanes = j["lanes"]
    max_term = j["first_term_max_days"]
    with path.open(newline="", encoding="utf-8") as fh:
        for n, row in enumerate(csv.DictReader(fh), start=2):
            report.rows += 1
            lic_type = (row.get("license_type") or "").strip().upper()
            if lic_type not in lanes:
                report.reject("lane_not_configured")
                continue
            if (row.get("holder_kind") or "").strip().lower() != "business":
                report.reject("not_a_business")
                continue
            if (row.get("status") or "").strip().lower() != "active":
                report.reject("status_not_active")
                continue
            try:
                eff = date.fromisoformat(row["effective_date"].strip())
                exp = date.fromisoformat(row["expiration_date"].strip())
            except (KeyError, ValueError):
                report.reject("unparseable_date")
                continue
            if (exp - eff).days > max_term:
                report.reject("renewal_not_first_term")
                continue
            report.kept += 1
            yield LicenseEvent(
                jurisdiction=CODE, license_type=lic_type,
                license_no=row["license_no"].strip(), trade=lanes[lic_type],
                freshness="ORIGINAL_DATE", event_date=eff.isoformat(), first_seen_date=None,
                legal_name=row["legal_name"].strip(), dba=(row.get("dba") or "").strip() or None,
                phone=row.get("phone"), street=row.get("street"), city=row.get("city"),
                postal=row.get("postal"), entity_id=(row.get("entity_id") or "").strip() or None,
                row_number=n, payload=row,
            )
