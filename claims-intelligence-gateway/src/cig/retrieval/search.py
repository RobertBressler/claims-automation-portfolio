"""Retrieval over the FICTIONAL claims manual and fee schedule (SQLite FTS5, BM25 ranking).

Used in two ways: validators attach the governing manual section to each exception (with the
section text as evidence), and the reviewer can search the manual from the document page.
Results always carry their section id and source so they can be cited.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from ..config import ROOT
from ..db import DB

REF_DIR = ROOT / "data" / "reference"
FICTIONAL_LABEL = "Fictional reference material for this demonstration - not an actual regulation or fee schedule."


@dataclass(frozen=True)
class Passage:
    section_id: str
    title: str
    body: str
    source: str


def manual_sections(path: Path = REF_DIR / "claims_manual.md") -> list[Passage]:
    text = path.read_text(encoding="utf-8")
    out = []
    for m in re.finditer(r"^## (CHM-[\d.]+) (.+?)\n(.*?)(?=^## |\Z)", text, re.S | re.M):
        out.append(Passage(m[1], m[2].strip(), " ".join(m[3].split()), "Claims Handling Manual (fictional)"))
    return out


def fee_schedule(path: Path = REF_DIR / "fee_schedule.csv") -> dict[str, tuple[str, Decimal]]:
    with path.open(encoding="utf-8") as f:
        return {r["code"]: (r["description"], Decimal(r["max_allowed_per_unit"])) for r in csv.DictReader(f)}


def index(conn: DB) -> int:
    conn.execute("DELETE FROM reference_fts")
    rows = [(p.section_id, p.title, p.body, p.source) for p in manual_sections()]
    for code, (desc, amount) in fee_schedule().items():
        rows.append((f"FEE-{code}", f"Fee schedule {code}", f"Procedure {code}: {desc}. Maximum allowed per unit ${amount}.",
                     "Westmark fee schedule (fictional)"))
    conn.executemany("INSERT INTO reference_fts(section_id, title, body, source) VALUES (?,?,?,?)", rows)
    return len(rows)


def search(conn: DB, query: str, limit: int = 5) -> list[Passage]:
    terms = [t for t in re.findall(r"[A-Za-z0-9]+", query) if len(t) > 1]
    if not terms:
        return []
    fts_query = " OR ".join(f'"{t}"' for t in terms)
    rows = conn.execute(
        "SELECT section_id, title, body, source FROM reference_fts WHERE reference_fts MATCH ? "
        "ORDER BY bm25(reference_fts, 2.0, 4.0, 1.0, 0.0) LIMIT ?", (fts_query, limit)).fetchall()
    return [Passage(r["section_id"], r["title"], r["body"], r["source"]) for r in rows]


def section(conn: DB, section_id: str) -> Passage | None:
    r = conn.execute("SELECT section_id, title, body, source FROM reference_fts WHERE section_id = ?",
                     (section_id,)).fetchone()
    return Passage(r["section_id"], r["title"], r["body"], r["source"]) if r else None
