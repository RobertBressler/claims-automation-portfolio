"""Render a frozen cohort as the morning work sheet (Markdown or CSV)."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import date

from . import cohort

OPENER = {
    "LAPSED": "Verification call: confirm whether coverage was replaced after the lapse on file.",
    "NO_RECORD": "Verification call: confirm whether the business has employees and coverage in force.",
    "EXEMPT_OFFICERS_ONLY": "Verification call: the exemption covers named officers only - ask about employees and subcontracted labour.",
}


def _mask(phone: str | None) -> str:
    """Sheets that leave the system show only the last four digits; the full
    number is released only by a successful claim in the ledger."""
    return f"***-***-{phone[-4:]}" if phone else "-"


def rows(conn: sqlite3.Connection, cohort_date: date) -> list[dict]:
    out = []
    for r in cohort.load(conn, cohort_date):
        reasons = json.loads(r["reasons"])
        out.append({
            "rank": r["rank"], "work_item": r["work_item_id"], "business": r["display_name"],
            "city": r["city"] or "", "coverage": r["coverage_status"], "score": r["score"],
            "why": "; ".join(f"+{p} {text}" for p, text in reasons if p),
            "opener": OPENER.get(r["coverage_status"], ""), "phone": _mask(r["phone_e164"]),
            "carried": bool(r["carried"]), "status": r["status"],
        })
    return out


def markdown(conn: sqlite3.Connection, cohort_date: date) -> str:
    meta = conn.execute("SELECT * FROM cohort WHERE cohort_date = ?", (cohort_date.isoformat(),)).fetchone()
    if meta is None:
        return f"No cohort has been built for {cohort_date}.\n"
    lines = [f"# Coverage verification queue - {cohort_date:%A %d %B %Y}", "",
             f"{meta['size']} of {meta['target']} slots filled."
             + (f" _{meta['short_reason']}_" if meta["short_reason"] else ""), "",
             "| # | Business | City | Coverage | Score | Why this business, today | Phone |",
             "|---|---|---|---|---|---|---|"]
    for r in rows(conn, cohort_date):
        carried = " (carried)" if r["carried"] else ""
        lines.append(f"| {r['rank']} | {r['business']}{carried} | {r['city']} | {r['coverage']} | {r['score']}"
                     f" | {r['why']} | {r['phone']} |")
    lines += ["", "Openers by coverage status:", ""]
    lines += [f"- **{k}**: {v}" for k, v in OPENER.items()]
    return "\n".join(lines) + "\n"


def csv_text(conn: sqlite3.Connection, cohort_date: date) -> str:
    data = rows(conn, cohort_date)
    buf = io.StringIO()
    fields = ["rank", "work_item", "business", "city", "coverage", "score", "why", "opener", "phone", "carried"]
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(data)
    return buf.getvalue()
