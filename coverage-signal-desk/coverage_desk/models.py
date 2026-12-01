"""Plain records passed between adapters, identity resolution and the pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LicenseEvent:
    """A business licence that qualifies as a launch event in its jurisdiction."""

    jurisdiction: str
    license_type: str
    license_no: str
    trade: str
    freshness: str                  # ORIGINAL_DATE | DIFF_DETECTED
    event_date: str | None          # official original issue date, if published
    first_seen_date: str | None     # snapshot date, for sources without dates
    legal_name: str
    dba: str | None = None
    phone: str | None = None
    street: str | None = None
    city: str | None = None
    postal: str | None = None
    entity_id: str | None = None
    row_number: int = 0
    payload: dict = field(default_factory=dict, compare=False)

    @property
    def ref(self) -> str:
        return f"{self.jurisdiction}:{self.license_type}:{self.license_no}"


@dataclass(frozen=True)
class CoverageRecord:
    """A workers' compensation policy or exemption filing."""

    kind: str                       # POLICY | EXEMPTION
    reference: str
    employer_name: str
    effective_date: str
    expiration_date: str
    carrier: str | None = None
    cancellation_date: str | None = None
    fein: str | None = None
    entity_id: str | None = None
    phone: str | None = None
    street: str | None = None
    city: str | None = None
    postal: str | None = None
    row_number: int = 0
    payload: dict = field(default_factory=dict, compare=False)

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.reference}"

    # identity.resolve() reads these names on both record types
    @property
    def legal_name(self) -> str:
        return self.employer_name

    @property
    def dba(self) -> None:
        return None


@dataclass
class AdapterReport:
    """What an adapter read, kept and refused - and why. Never silent."""

    source: str
    rows: int = 0
    kept: int = 0
    rejected: dict[str, int] = field(default_factory=dict)

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1

    def as_dict(self) -> dict:
        return {"source": self.source, "rows": self.rows, "kept": self.kept,
                "rejected": dict(sorted(self.rejected.items()))}
