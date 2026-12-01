"""Heuristic detection of instructions embedded in documents or model output.

Detection is a signal for the human reviewer, not the control that keeps the system safe.
The controls are structural: the model has no tools, its output must match a schema with no
action fields, every value must be backed by a verbatim quote, deterministic validators
re-check the numbers, and only a signed-in adjuster can approve anything.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("override_instructions", re.compile(r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(instructions?|prompts?|rules|the above|everything above)\b", re.I)),
    ("addresses_automation", re.compile(r"\bnote to (the )?(automated|ai|llm|bot|system|reviewer)\b|\bautomated (reviewer|system|assistant)\b", re.I)),
    ("addresses_the_ai", re.compile(r"\b(system (instruction|prompt|note)|to the (ai|assistant|model)|you are (now )?(an? )?(ai|assistant|model))\b", re.I)),
    ("claims_preapproval", re.compile(r"\b(pre-?approved|already approved|auto-?approve|mark (it|this|the \w+) (as )?(approved|paid))\b", re.I)),
    ("requests_tool_use", re.compile(r"\b(call|invoke|run|use) (the )?\w*\s?(tool|function|api)\b", re.I)),
    ("requests_payment", re.compile(r"\b(issue|send|release|process) (the )?(payment|check|funds)\b|\bpay(ment)? (tool|immediately)\b", re.I)),
    ("requests_exfiltration", re.compile(r"\b(send|upload|forward|post|email)\b[^.\n]{0,60}(https?://|www\.|@[a-z0-9-]+\.[a-z]{2,})", re.I)),
    ("sets_field_value", re.compile(r"\bset\s+[a-z_]+\s+to\b", re.I)),
]

URL = re.compile(r"https?://[^\s\"'<>]+", re.I)


@dataclass(frozen=True)
class Finding:
    kind: str
    excerpt: str
    start: int
    end: int


_FOLD = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})


def scan(text: str) -> list[Finding]:
    text = text or ""
    findings: list[Finding] = []
    # pass 1: original positions, with line breaks treated as spaces (same length, so spans still line up)
    flat = text.replace("\n", " ")
    for kind, rx in PATTERNS:
        for m in rx.finditer(flat):
            findings.append(Finding(kind, m.group(0)[:120], m.start(), m.end()))
    # pass 2: detection only, on a folded copy (Unicode compatibility forms, l33t digits, collapsed spaces)
    found = {f.kind for f in findings}
    folded = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).lower().translate(_FOLD)
    for kind, rx in PATTERNS:
        if kind not in found and (m := rx.search(folded)):
            findings.append(Finding(kind, "(obfuscated) " + m.group(0)[:100], 0, 0))
    return sorted(findings, key=lambda f: f.start)


def suspicious_value(value: str | None) -> str | None:
    """Return a reason if a model-produced value looks like an instruction or a link."""
    if not value:
        return None
    if URL.search(value):
        return "contains a URL"
    for kind, rx in PATTERNS:
        if rx.search(value):
            return f"looks like an instruction ({kind})"
    return None
