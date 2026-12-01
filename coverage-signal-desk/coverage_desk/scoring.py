"""Explainable priority score. Every point carries the sentence that earned it,
so the person making the call - and an auditor afterwards - can see why."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Scored:
    score: int
    reasons: list[tuple[int, str]]


def score(*, coverage_code: str, trade: str, event_age_days: int | None, credential_count: int,
          cfg) -> Scored:
    w = cfg.scoring
    t = cfg.trade(trade)
    reasons: list[tuple[int, str]] = []

    gap = w["gap"].get(coverage_code, 0)
    reasons.append((gap, {
        "LAPSED": "coverage lapsed recently with no replacement on file",
        "NO_RECORD": "no workers' compensation policy or exemption on file",
        "EXEMPT_OFFICERS_ONLY": "officer exemption only - employees would be uncovered",
    }.get(coverage_code, coverage_code)))

    tier = t["hazard_tier"]
    reasons.append((w["hazard"][tier], f"{tier.lower()} hazard trade: class {t['class_code']} {t['class_label']}"))

    if event_age_days is None:
        reasons.append((w["freshness_unknown_date"], "new in the regulator's file (source publishes no issue date)"))
    else:
        pts = next((p for limit, p in w["freshness"] if event_age_days <= limit), 0)
        reasons.append((pts, f"licensed {event_age_days} day(s) ago"))

    if credential_count > 1:
        reasons.append((w["multi_credential"], f"{credential_count} new credentials - growing operation"))

    return Scored(sum(p for p, _ in reasons), reasons)
