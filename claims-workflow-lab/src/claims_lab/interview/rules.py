"""Server-side routing rules.

Reads the versioned YAML rules file and turns one caller utterance (plus any
structured answers) into a list of signals. This module knows nothing about
the conversation; it only answers "what does this statement raise?".

Each phrase match is judged in context before it counts:
  negation  ("I have not missed work")          -> not asserted
  subject   ("my brother had a concussion")     -> not asserted for caller-only rules
  timing    ("my concussion was ten years ago") -> noted, not escalated
  certainty ("they are checking for a concussion") -> raised, recorded as suspected
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

AUX_NEGATIONS = {"don't", "didn't", "doesn't", "haven't", "hasn't", "hadn't", "wasn't", "weren't",
                 "isn't", "aren't", "won't", "wouldn't", "ain't"}
INTERJECTION = re.compile(r"^(?:(?:yes|yeah|yep|no|nope|well|um|uh|okay|ok|so|oh)[,.!]\s+)+")
CLAUSE_SPLIT = re.compile(
    r"[.;!?]+\s*|,?\s+\b(?:but|because|although|though|however|except)\b\s+"
    r"|,?\s+and\s+(?=(?:i|i'm|i've|i'd|he|she|they|we|my|the|it)\b)|,?\s+so\s+(?=(?:i|my|they|he|she)\b)")
RANK = {"triggered": 3, "noted": 2, "not_asserted": 1}
PRIORITY_RANK = {"note": 0, "review": 1, "urgent": 2, "emergency": 3}


@dataclass
class Rule:
    reason_code: str
    category: str
    priority: str
    required_action: str
    patterns: list[re.Pattern]
    answer_triggers: list[dict]
    subject: str
    timing: str
    always: str | None
    instruction: str | None
    examples: list[dict]
    description: str


@dataclass
class RuleSet:
    version: str
    rules: list[Rule]
    context: dict
    system_conditions: dict
    emergency_instructions: dict
    uncertainty: re.Pattern
    third_party: re.Pattern
    first_person: re.Pattern
    historical: re.Pattern

    def by_code(self, code: str) -> Rule | None:
        return next((r for r in self.rules if r.reason_code == code), None)


@lru_cache(maxsize=4)
def load_rules(path: str | Path) -> RuleSet:
    raw = yaml.safe_load(Path(path).read_text())
    ctx = raw["context"]
    rules = [Rule(
        reason_code=r["reason_code"], category=r["category"], priority=r["priority"],
        required_action=r["required_action"], patterns=[re.compile(p) for p in r.get("patterns", [])],
        answer_triggers=r.get("answer_triggers", []), subject=r.get("subject", "caller_only"),
        timing=r.get("timing", "current_only"), always=r.get("always"), instruction=r.get("instruction"),
        examples=r.get("examples", []), description=r.get("description", ""),
    ) for r in raw["rules"]]
    codes = [r.reason_code for r in rules]
    assert len(codes) == len(set(codes)), "duplicate reason_code in rules file"
    return RuleSet(version=raw["version"], rules=rules, context=ctx, system_conditions=raw["system_conditions"],
                   emergency_instructions=raw["emergency_instructions"],
                   uncertainty=re.compile(ctx["uncertainty"]), third_party=re.compile(ctx["third_party"]),
                   first_person=re.compile(ctx["first_person"]), historical=re.compile(ctx["historical"]))


def normalize(text: str) -> str:
    t = text.lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"\s+", " ", t).strip()
    return INTERJECTION.sub("", t)


def clauses(text: str) -> list[str]:
    return [c.strip(" ,") for c in CLAUSE_SPLIT.split(normalize(text)) if c and c.strip(" ,")]


def _negated(rs: RuleSet, before: str) -> bool:
    before = rs.uncertainty.sub(" ", before)          # "not sure" is uncertainty, not denial
    if any(p in before[-45:] for p in rs.context["negation_phrases"]):
        return True
    tokens = re.findall(r"[a-z']+", before)[-rs.context["negation_window_tokens"]:]
    return any(t in rs.context["negation_tokens"] or t in AUX_NEGATIONS for t in tokens)


def _third_party(rs: RuleSet, before: str, matched: str) -> bool:
    cues = list(rs.third_party.finditer(before))
    if not cues:
        return False
    return not rs.first_person.search(before[cues[-1].end():]) and not rs.first_person.search(matched)


def evaluate(rs: RuleSet, text: str | None, answers: list[dict] | None = None, ref: str = "") -> list[dict]:
    """Return one signal per rule that matched, keeping the strongest outcome."""
    best: dict[str, dict] = {}

    def keep(rule: Rule, outcome: str, ctx: dict, quote: str, kind: str = "transcript") -> None:
        sig = {"reason_code": rule.reason_code, "category": rule.category, "priority": rule.priority,
               "outcome": outcome, "context": ctx, "evidence": {"kind": kind, "ref": ref, "quote": quote}}
        cur = best.get(rule.reason_code)
        if cur is None or RANK[outcome] > RANK[cur["outcome"]]:
            best[rule.reason_code] = sig

    for clause in clauses(text or ""):
        uncertain = bool(rs.uncertainty.search(clause))
        historical = bool(rs.historical.search(clause))
        for rule in rs.rules:
            for pat in rule.patterns:
                for m in pat.finditer(clause):
                    before = clause[:m.start()]
                    ctx = {"negated": _negated(rs, before),
                           "subject": "third_party" if _third_party(rs, before, m.group(0)) else "caller",
                           "timing": "historical" if historical else "current",
                           "certainty": "suspected" if uncertain else "stated"}
                    if rule.always:
                        outcome = rule.always
                    elif ctx["negated"]:
                        outcome = "not_asserted"
                    elif ctx["subject"] == "third_party" and rule.subject == "caller_only":
                        outcome = "not_asserted"
                    elif ctx["timing"] == "historical" and rule.timing == "current_only":
                        outcome = "noted"
                    else:
                        outcome = "triggered"
                    keep(rule, outcome, ctx, clause)
    for ans in answers or []:
        if ans.get("state") != "known":
            continue
        for rule in rs.rules:
            for trig in rule.answer_triggers:
                if trig["field"] == ans["field"] and trig["equals"] == ans["value"]:
                    quote = "; ".join(e.get("quote") or "" for e in ans.get("evidence", [])) or str(ans["value"])
                    keep(rule, "triggered",
                         {"negated": False, "subject": "caller", "timing": "current",
                          "certainty": "suspected" if ans.get("certainty") == "uncertain" else "stated"},
                         f"structured answer {ans['field']}={ans['value']!r} ({quote})", kind="question_context")
    return sorted(best.values(), key=lambda s: (-PRIORITY_RANK[s["priority"]], s["reason_code"]))


def route_for(open_priorities: list[str]) -> tuple[str, str]:
    """Summarise open escalations as a route. The 'nothing raised' route is
    deliberately worded as pending: absence of a trigger is not a classification."""
    top = max(open_priorities, key=lambda p: PRIORITY_RANK[p], default=None)
    if top == "emergency":
        return "possible_emergency", "Possible current emergency - emergency guidance given; human review required"
    if top == "urgent":
        return "urgent_human_review", "Urgent human review required"
    if top == "review":
        return "human_review", "Human review required"
    return ("potentially_medical_only_pending_review",
            "Potentially medical-only - pending human review (no concern raised so far; not a classification)")
