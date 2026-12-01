"""Load and validate config/lanes.json. Nothing else in the code base holds a
jurisdiction, trade mapping, day count or weight."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "lanes.json"
FRESHNESS = {"ORIGINAL_DATE", "DIFF_DETECTED"}
SCHEMA_HARD_MAX = 20  # mirrored by the cohort_entry_hard_max trigger


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    raw: dict[str, Any]

    @property
    def jurisdictions(self) -> dict[str, dict[str, Any]]:
        return self.raw["jurisdictions"]

    def jurisdiction(self, code: str) -> dict[str, Any]:
        return self.jurisdictions[code]

    def trade(self, name: str) -> dict[str, Any]:
        return self.raw["trades"][name]

    @property
    def coverage(self) -> dict[str, int]:
        return self.raw["coverage"]

    @property
    def cohort(self) -> dict[str, int]:
        return self.raw["cohort"]

    @property
    def scoring(self) -> dict[str, Any]:
        return self.raw["scoring"]


def load(path: str | Path | None = None) -> Config:
    raw = json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding="utf-8"))
    validate(raw)
    return Config(raw)


def validate(raw: dict[str, Any]) -> None:
    problems: list[str] = []
    trades = raw.get("trades", {})
    grace = raw.get("coverage", {}).get("filing_grace_days", 0)
    for code, j in raw.get("jurisdictions", {}).items():
        if j.get("freshness") not in FRESHNESS:
            problems.append(f"{code}: freshness must be one of {sorted(FRESHNESS)}")
        window = j.get("eligibility_window_days", 0)
        if window <= grace:
            problems.append(f"{code}: eligibility window ({window}d) must exceed the filing grace ({grace}d)")
        for lane, trade in j.get("lanes", {}).items():
            if trade not in trades:
                problems.append(f"{code}/{lane}: unknown trade {trade!r}")
    for name, t in trades.items():
        if t.get("hazard_tier") not in raw.get("scoring", {}).get("hazard", {}):
            problems.append(f"trade {name}: hazard tier {t.get('hazard_tier')!r} has no weight")
    cohort = raw.get("cohort", {})
    if not 0 < cohort.get("target", 0) <= cohort.get("hard_max", 0) <= SCHEMA_HARD_MAX:
        problems.append(f"cohort: require 0 < target <= hard_max <= {SCHEMA_HARD_MAX}")
    if problems:
        raise ConfigError("; ".join(problems))
