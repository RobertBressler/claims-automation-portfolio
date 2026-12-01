"""Sensitive-data minimisation applied before a document is shown to a model or a person.

- Social Security numbers are masked to the last four digits. Separated forms (123-45-6789,
  123.45.6789, en dash, spaces, no-break spaces) are masked anywhere; an unseparated nine-digit
  number is masked only next to an SSN label, so invoice numbers are not mangled.
- Dates of birth are removed, labelled ("Date of Birth:", "DOB", "born on") anywhere in a line.
The original text is kept only in the local database for the record; the model, the UI,
logs and the downstream payload work from the masked text. Pattern-based masking can miss
unusual formats; see docs/SECURITY.md.
"""

from __future__ import annotations

import re
import unicodedata

SEP = r"[\s.\-‐-― ]"
SSN = re.compile(rf"(?<![\d*])\d{{3}}{SEP}{{1,2}}\d{{2}}{SEP}{{1,2}}(\d{{4}})(?!\d)")
SSN_LABELLED = re.compile(r"(?i)\b(ssn|social security(?: number| no\.?| #)?|ss#)(\W{0,6})(\d{5})(\d{4})(?!\d)")
DATE = r"(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4}|\d{4}-\d{2}-\d{2})"
DOB = re.compile(rf"(?i)\b(date of birth|birth ?date|d\.?o\.?b\.?|born(?: on)?)(\s*[:#(]?\s*){DATE}")
DOB_LINE = re.compile(r"(?im)^(\s*(?:date of birth|dob|birth date)\s*[:#]?\s*)(\S.*)$")


def mask(text: str) -> tuple[str, dict[str, int]]:
    counts = {"ssn": 0, "dob": 0}
    out = unicodedata.normalize("NFKC", text)

    def _ssn(m: re.Match) -> str:
        counts["ssn"] += 1
        return "***-**-" + m.group(1)

    def _ssn_l(m: re.Match) -> str:
        counts["ssn"] += 1
        return f"{m.group(1)}{m.group(2)}***-**-{m.group(4)}"

    def _dob(m: re.Match) -> str:
        counts["dob"] += 1
        return m.group(1) + m.group(2) + "[REDACTED]"

    out = SSN.sub(_ssn, out)
    out = SSN_LABELLED.sub(_ssn_l, out)
    out = DOB.sub(_dob, out)
    out = DOB_LINE.sub(lambda m: m.group(0) if "[REDACTED]" in m.group(2) else _dob_line(m, counts), out)
    return out, counts


def _dob_line(m: re.Match, counts: dict) -> str:
    counts["dob"] += 1
    return m.group(1) + "[REDACTED]"
