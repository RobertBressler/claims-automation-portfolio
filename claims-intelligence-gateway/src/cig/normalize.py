"""Deterministic normalisation of values copied from documents.

The model is asked to copy values exactly as written; this module turns them into
canonical forms (ISO dates, two-decimal amounts, digit-only identifiers). Keeping this
out of the model means the same input always normalises the same way and can be tested.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"])}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9

_NUMERIC_DATE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})\b")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NAMED_DATE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\b")
_AMOUNT = re.compile(r"(?<![\w.])-?\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![\d,]*\d)")


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_dates(text: str | None) -> list[date]:
    """All calendar dates written in `text`, in order of appearance."""
    if not text:
        return []
    found: list[tuple[int, date]] = []
    for m in _ISO_DATE.finditer(text):
        if (dt := _mk(int(m[1]), int(m[2]), int(m[3]))):
            found.append((m.start(), dt))
    for m in _NUMERIC_DATE.finditer(text):
        y = int(m[3])
        y = y + 2000 if y < 100 else y
        if (dt := _mk(y, int(m[1]), int(m[2]))):
            found.append((m.start(), dt))
    for m in _NAMED_DATE.finditer(text):
        month = MONTHS.get(m[1].lower())
        if month and (dt := _mk(int(m[3]), month, int(m[2]))):
            found.append((m.start(), dt))
    return [d for _, d in sorted(found, key=lambda x: x[0])]


def parse_date(value: str | None) -> date | None:
    dates = find_dates(value)
    return dates[0] if dates else None


def find_amounts(text: str | None) -> list[Decimal]:
    if not text:
        return []
    out = []
    for m in _AMOUNT.finditer(text):
        whole = m[1].replace(",", "")
        frac = (m[2] or "0").ljust(2, "0")
        try:
            out.append(Decimal(f"{whole}.{frac}"))
        except InvalidOperation:
            continue
    return out


def parse_amount(value: str | None) -> Decimal | None:
    """Parse a money amount. Rejects values with no digits or with more than one amount."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    negative = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    amounts = find_amounts(s.strip("()").lstrip("-"))
    if len(amounts) != 1:
        return None
    return -amounts[0] if negative else amounts[0]


def fmt_amount(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.quantize(Decimal('0.01'))}"


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def alnum(value: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", value or "").upper()


def ssn_last4(value: str | None) -> str | None:
    d = digits(value)
    return d[-4:] if len(d) >= 4 else None


def claim_number(value: str | None) -> str | None:
    if not value:
        return None
    m = re.search(r"\b([A-Za-z]{2})\s*-?\s*(\d{4})\s*-?\s*(\d{6})\b", value)
    return f"{m[1].upper()}-{m[2]}-{m[3]}" if m else None  # anything else is not a claim number


def npi(value: str | None) -> str | None:
    d = digits(value)
    return d or None


def npi_is_valid(value: str | None) -> bool:
    """NPI check digit: Luhn over '80840' + first nine digits."""
    d = digits(value)
    if len(d) != 10:
        return False
    payload = "80840" + d[:9]
    total = 0
    for i, ch in enumerate(reversed(payload)):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return (10 - total % 10) % 10 == int(d[9])


def work_status(value: str | None) -> str | None:
    if not value:
        return None
    v = value.lower()
    if re.search(r"\b(no work|off work|not to work|totally restricted|unable to work|tTD)\b", v, re.I):
        return "no_work"
    if re.search(r"\b(modified|light duty|restricted duty|restrictions?)\b", v) and "no restrictions" not in v:
        return "modified_duty"
    if re.search(r"\b(full duty|regular duty|no restrictions|unrestricted)\b", v):
        return "full_duty"
    return None


def integer(value: str | None) -> int | None:
    d = re.search(r"\d+", value or "")
    return int(d[0]) if d else None


def words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "for", "with", "while", "was", "her", "his", "he",
        "she", "from", "by", "is", "be", "that", "this", "as", "employee", "no"}


def token_set(text: str | None) -> set[str]:
    return {w for w in words(text) if w not in STOP}


def text_similarity(a: str | None, b: str | None) -> float:
    """Token F1 between two short texts (0..1). Used for free-text fields."""
    ta, tb = token_set(a), token_set(b)
    if not ta or not tb:
        return 0.0
    overlap = len(ta & tb)
    if overlap == 0:
        return 0.0
    p, r = overlap / len(ta), overlap / len(tb)
    return 2 * p * r / (p + r)


def name_key(name: str | None) -> str:
    """Comparable person/organisation name: lowercase words, middle initials dropped."""
    return " ".join(w for w in words(name) if len(w) > 1)


def names_match(a: str | None, b: str | None) -> bool:
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    sa, sb = set(ka.split()), set(kb.split())
    return len(sa & sb) >= min(2, len(sa), len(sb))
