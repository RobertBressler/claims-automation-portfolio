"""Normalisation used for identity keys. Pure functions, no I/O."""

from __future__ import annotations

import re
import unicodedata

_SUFFIXES = {"llc", "l l c", "inc", "incorporated", "corp", "corporation", "co", "company",
             "ltd", "limited", "pllc", "pa", "lp", "llp"}
_STREET = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr",
           "lane": "ln", "court": "ct", "highway": "hwy", "parkway": "pkwy", "place": "pl",
           "north": "n", "south": "s", "east": "e", "west": "w"}
_MOJIBAKE_MARKERS = ("Ã", "â€", "Â")


def phone_e164(raw: str | None) -> str | None:
    """US numbers only. Returns None rather than guessing."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01" or digits[3] in "01":
        return None
    return "+1" + digits


def company(name: str | None) -> str | None:
    """Order-insensitive, suffix-free company key. Only meaningful within one
    locality: 'A-1 Plumbing' exists in many towns."""
    if not name:
        return None
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    tokens = [t for t in text.split() if t not in _SUFFIXES and t != "the"]
    return " ".join(sorted(tokens)) or None


def address(street: str | None, postal: str | None) -> str | None:
    if not street or not postal:
        return None
    text = re.sub(r"(?:\b(?:suite|ste|unit|apt)\b|#)\s*[a-z0-9-]+", " ", street.lower())
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    tokens = [_STREET.get(t, t) for t in text.split()]
    tokens = [t for t in tokens if t]
    zip5 = re.sub(r"\D", "", postal)[:5]
    if not tokens or len(zip5) != 5:
        return None
    return " ".join(tokens) + "|" + zip5


def locality(city: str | None) -> str | None:
    return re.sub(r"[^a-z]+", "", city.lower()) or None if city else None


def demojibake(text: str | None) -> str | None:
    """Repair UTF-8 that was decoded as Latin-1, only when a marker is present
    and the round trip is lossless. Anything else is returned untouched."""
    if not text or not any(m in text for m in _MOJIBAKE_MARKERS):
        return text
    try:
        repaired = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text
    return repaired if repaired.encode("utf-8").decode("latin-1") == text else text


def credential(jurisdiction: str, license_type: str, number: str) -> str:
    return f"{jurisdiction.upper()}:{license_type.upper()}:{re.sub(r'[^A-Z0-9]', '', number.upper())}"


def fein(raw: str | None) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    return digits if len(digits) == 9 else None
