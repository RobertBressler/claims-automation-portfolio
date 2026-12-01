"""Eastmere (fictional) regulator: publishes active licences with NO issue date.

* The trigger is a snapshot diff. The first snapshot ever ingested is the
  BASELINE and produces no events - everything in it already existed.
* A later appearance is labelled "first appeared in the file", never "was
  issued". ``event_date`` stays NULL; the schema refuses anything else.
* The export contains mojibake (UTF-8 decoded as Latin-1); names are repaired
  only when the round trip is lossless.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterator

from ..models import AdapterReport, LicenseEvent
from ..normalize import demojibake

CODE = "EM"


def rows(path: Path, cfg, report: AdapterReport) -> Iterator[tuple[int, dict, str, str]]:
    """Yield (row_number, row, license_type, license_no) for in-lane business rows."""
    lanes = cfg.jurisdiction(CODE)["lanes"]
    with path.open(newline="", encoding="utf-8") as fh:
        for n, row in enumerate(csv.DictReader(fh), start=2):
            report.rows += 1
            lic_type = (row.get("lic_type") or "").strip().upper()
            if lic_type not in lanes:
                report.reject("lane_not_configured")
                continue
            if (row.get("lic_status") or "").strip().lower() != "current":
                report.reject("status_not_current")
                continue
            if (row.get("entity_type") or "").strip().lower() != "business":
                report.reject("not_a_business")
                continue
            yield n, row, lic_type, row["lic_number"].strip()


def to_event(n: int, row: dict, lic_type: str, lic_no: str, snapshot_date: str, cfg) -> LicenseEvent:
    return LicenseEvent(
        jurisdiction=CODE, license_type=lic_type, license_no=lic_no,
        trade=cfg.jurisdiction(CODE)["lanes"][lic_type], freshness="DIFF_DETECTED",
        event_date=None, first_seen_date=snapshot_date,
        legal_name=demojibake(row["business_name"].strip()),
        dba=demojibake((row.get("trade_name") or "").strip()) or None,
        phone=row.get("phone"), street=row.get("address"), city=row.get("city"),
        postal=row.get("zip"), entity_id=(row.get("registry_id") or "").strip() or None,
        row_number=n, payload=row,
    )
