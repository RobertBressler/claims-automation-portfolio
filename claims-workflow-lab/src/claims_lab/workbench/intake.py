"""Map inbound reports into canonical facts.

Three inbound shapes are supported:
  * the workbench form / form JSON
  * SIM-CARRIER-A  - a flat, abbreviated format with US dates and Y/N/U flags
  * SIM-CARRIER-B  - a nested format with ISO or partial dates and yes/no/unknown strings

Both carrier formats are SIMULATED. They were invented for this demo to show
format mapping; they are not any real carrier's or vendor's specification.

Mapping rules that matter:
  * absent / blank  -> no fact at all ("not provided")
  * explicit unknown -> a fact with state "unknown" (never coerced to false)
  * a value that cannot be normalised is kept raw, reported as an issue, and
    never replaced with a guess
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..contract.models import FIELD_SPECS, DateValue, FormReport

MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"])}


@dataclass
class MappedFact:
    field: str
    state: str            # known | unknown
    value: Any
    pointer: str          # JSON pointer into the original payload
    raw: Any


@dataclass
class Mapping:
    source_system: str
    source_record_id: str | None
    observed_at: str | None = None
    facts: list[MappedFact] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    unmapped_keys: list[str] = field(default_factory=list)


# ----------------------------------------------------------------- dates
def _valid(y: int, m: int, d: int) -> bool:
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def normalize_date(raw: Any, style: str = "iso") -> DateValue | None:
    """Return a DateValue, or None when `raw` cannot be read as a date.

    style: "iso" (YYYY-MM-DD[...]), "us" (MM/DD/YYYY) or "parts" ({year, month, day}).
    Partial dates keep their real precision; nothing is filled in.
    """
    if style == "parts":
        if not isinstance(raw, dict) or not isinstance(raw.get("year"), int):
            return None
        y, m, d = raw["year"], raw.get("month"), raw.get("day")
        if m is None:
            return DateValue(value=f"{y:04d}", precision="year", raw=str(raw))
        if not (isinstance(m, int) and 1 <= m <= 12):
            return None
        if d is None:
            return DateValue(value=f"{y:04d}-{m:02d}", precision="month", raw=str(raw))
        if not (isinstance(d, int) and _valid(y, m, d)):
            return None
        return DateValue(value=f"{y:04d}-{m:02d}-{d:02d}", precision="day", raw=str(raw))
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if style == "us":
        m_ = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(\s.*)?", s)
        if m_ and _valid(int(m_[3]), int(m_[1]), int(m_[2])):
            return DateValue(value=f"{int(m_[3]):04d}-{int(m_[1]):02d}-{int(m_[2]):02d}", precision="day", raw=raw)
        return None
    m_ = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})([T ].*)?", s)
    if m_ and _valid(int(m_[1]), int(m_[2]), int(m_[3])):
        return DateValue(value=f"{m_[1]}-{m_[2]}-{m_[3]}", precision="day", raw=raw)
    m_ = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if m_ and 1 <= int(m_[2]) <= 12:
        return DateValue(value=s, precision="month", raw=raw)
    return None


def _text(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


class _Builder:
    def __init__(self, mapping: Mapping):
        self.m = mapping

    def text(self, fieldname: str, raw: Any, pointer: str) -> None:
        s = _text(raw)
        if s is None:
            return
        if s.lower() in ("unknown", "unk", "n/a"):
            self.m.facts.append(MappedFact(fieldname, "unknown", None, pointer, raw))
        else:
            self.m.facts.append(MappedFact(fieldname, "known", s, pointer, raw))

    def tri(self, fieldname: str, raw: Any, pointer: str, table: dict) -> None:
        if raw is None or raw == "":
            return
        key = raw.strip().lower() if isinstance(raw, str) else raw
        if key not in table:
            self.m.issues.append(f"{fieldname}: value {raw!r} at {pointer} is not a recognised flag; kept raw, not mapped")
            return
        v = table[key]
        self.m.facts.append(MappedFact(fieldname, "unknown" if v is None else "known", v, pointer, raw))

    def date(self, fieldname: str, raw: Any, pointer: str, style: str) -> None:
        if raw is None or raw == "":
            return
        if isinstance(raw, str) and raw.strip().lower() == "unknown":
            self.m.facts.append(MappedFact(fieldname, "unknown", None, pointer, raw))
            return
        dv = normalize_date(raw, style)
        if dv is None:
            self.m.issues.append(f"{fieldname}: could not normalise {raw!r} at {pointer}; original kept, no date invented")
            return
        if dv.precision != "day":
            self.m.issues.append(f"{fieldname}: source gave only {dv.precision} precision ({dv.value}); day not invented")
        self.m.facts.append(MappedFact(fieldname, "known", dv.model_dump(), pointer, raw))

    def enum(self, fieldname: str, raw: Any, pointer: str, table: dict) -> None:
        s = _text(raw)
        if s is None:
            return
        key = s.lower()
        if key in table:
            v = table[key]
            self.m.facts.append(MappedFact(fieldname, "unknown" if v is None else "known", v, pointer, raw))
        elif key in FIELD_SPECS[fieldname]["values"]:
            self.m.facts.append(MappedFact(fieldname, "known", key, pointer, raw))
        else:
            self.m.issues.append(f"{fieldname}: value {raw!r} at {pointer} has no canonical mapping; kept raw")


YES_NO_UNKNOWN = {"yes": True, "no": False, "unknown": None}


# ----------------------------------------------------------------- form
def map_form(report: FormReport) -> Mapping:
    m = Mapping("form", report.source_record_id)
    b = _Builder(m)
    for name in ("claimant_name", "employer_name", "policy_number", "jurisdiction_state",
                 "incident_description", "body_part", "injury_description",
                 "restrictions_detail", "outstanding_information"):
        b.text(name, getattr(report, name), f"/{name}")
    for name in ("date_of_injury", "date_reported"):
        b.date(name, getattr(report, name), f"/{name}", "iso")
    for name in ("treatment_received", "missed_work", "reduced_hours", "restrictions"):
        b.tri(name, getattr(report, name), f"/{name}", YES_NO_UNKNOWN)
    b.enum("treatment_level", report.treatment_level, "/treatment_level", {"unknown": None})
    return m


# ----------------------------------------------------------------- SIM-CARRIER-A
class CarrierA(BaseModel):
    """SIMULATED flat feed ("Northfield Mutual", fictional). Dates MM/DD/YYYY, flags Y/N/U."""
    model_config = ConfigDict(extra="allow")
    formatVersion: str = Field(pattern=r"^A\d+$")
    claimRef: str = Field(min_length=3)
    rcvdTs: str | None = None
    empName: str | None = None
    polNo: str | None = None
    state: str | None = None
    wkrFirst: str | None = None
    wkrLast: str | None = None
    doi: str | None = None
    dor: str | None = None
    accDesc: str | None = None
    bodyPart: str | None = None
    injDesc: str | None = None
    lostTimeInd: str | None = None
    redHrsInd: str | None = None
    rtwRestrInd: str | None = None
    restrNotes: str | None = None
    txInd: str | None = None
    txType: str | None = None


YNU = {"y": True, "n": False, "u": None}
A_TX = {"none": "none", "firstaid": "first_aid", "clinic": "clinic_or_urgent_care", "er": "emergency_room",
        "obs": "hospital_observation", "inpt": "inpatient_admission", "unk": None}


def map_carrier_a(p: CarrierA) -> Mapping:
    m = Mapping("sim_carrier_a", p.claimRef)
    b = _Builder(m)
    name = " ".join(x for x in (_text(p.wkrFirst), _text(p.wkrLast)) if x)
    b.text("claimant_name", name, "/wkrFirst+/wkrLast")
    b.text("employer_name", p.empName, "/empName")
    b.text("policy_number", p.polNo, "/polNo")
    b.text("jurisdiction_state", p.state, "/state")
    b.date("date_of_injury", p.doi, "/doi", "us")
    b.date("date_reported", p.dor, "/dor", "us")
    b.text("incident_description", p.accDesc, "/accDesc")
    b.text("body_part", p.bodyPart, "/bodyPart")
    b.text("injury_description", p.injDesc, "/injDesc")
    b.tri("missed_work", p.lostTimeInd, "/lostTimeInd", YNU)
    b.tri("reduced_hours", p.redHrsInd, "/redHrsInd", YNU)
    b.tri("restrictions", p.rtwRestrInd, "/rtwRestrInd", YNU)
    b.text("restrictions_detail", p.restrNotes, "/restrNotes")
    b.tri("treatment_received", p.txInd, "/txInd", YNU)
    b.enum("treatment_level", p.txType, "/txType", A_TX)
    m.unmapped_keys = sorted((p.model_extra or {}).keys())
    return m


# ----------------------------------------------------------------- SIM-CARRIER-B
class _BMeta(BaseModel):
    model_config = ConfigDict(extra="allow")
    submissionId: str = Field(min_length=3)
    submittedAt: str | None = None


class CarrierB(BaseModel):
    """SIMULATED nested feed ("Harbor TPA", fictional). ISO or {year,month,day} dates; yes/no/unknown strings."""
    model_config = ConfigDict(extra="allow")
    schema_: str = Field(alias="schema", pattern=r"^harbor\.fnol/\d+$")
    meta: _BMeta
    employer: dict = {}
    employee: dict = {}
    injury: dict = {}
    treatment: dict = {}
    work: dict = {}


B_TRI = {"yes": True, "no": False, "unknown": None, True: True, False: False}
B_TX = {"none": "none", "first_aid": "first_aid", "urgent_care": "clinic_or_urgent_care",
        "clinic": "clinic_or_urgent_care", "emergency_department": "emergency_room",
        "observation": "hospital_observation", "inpatient": "inpatient_admission", "unknown": None}


def map_carrier_b(p: CarrierB) -> Mapping:
    m = Mapping("sim_carrier_b", p.meta.submissionId)
    b = _Builder(m)
    full = _text(p.employee.get("fullName"))
    if full and "," in full:                       # "Last, First" -> "First Last"
        last, first = [x.strip() for x in full.split(",", 1)]
        full = f"{first} {last}".strip()
    b.text("claimant_name", full, "/employee/fullName")
    b.text("employer_name", p.employer.get("legalName"), "/employer/legalName")
    b.text("policy_number", (p.employer.get("policy") or {}).get("number"), "/employer/policy/number")
    b.text("jurisdiction_state", p.employer.get("jurisdiction"), "/employer/jurisdiction")
    for fieldname, key in (("date_of_injury", "occurred"), ("date_reported", "reportedToEmployer")):
        raw = p.injury.get(key)
        b.date(fieldname, raw, f"/injury/{key}", "parts" if isinstance(raw, dict) else "iso")
    b.text("incident_description", p.injury.get("narrative"), "/injury/narrative")
    parts = p.injury.get("bodyParts")
    b.text("body_part", ", ".join(parts) if isinstance(parts, list) else parts, "/injury/bodyParts")
    b.text("injury_description", p.injury.get("description"), "/injury/description")
    b.tri("treatment_received", p.treatment.get("received"), "/treatment/received", B_TRI)
    b.enum("treatment_level", p.treatment.get("setting"), "/treatment/setting", B_TX)
    b.tri("missed_work", p.work.get("lostTime"), "/work/lostTime", B_TRI)
    b.tri("reduced_hours", p.work.get("reducedSchedule"), "/work/reducedSchedule", B_TRI)
    restr = p.work.get("restrictions") or {}
    b.tri("restrictions", restr.get("present"), "/work/restrictions/present", B_TRI)
    b.text("restrictions_detail", restr.get("notes"), "/work/restrictions/notes")
    m.unmapped_keys = sorted((p.model_extra or {}).keys())
    return m


CARRIER_FORMATS = {
    "sim-carrier-a": (CarrierA, map_carrier_a, "SIMULATED flat format 'Northfield Mutual A1' (fictional)"),
    "sim-carrier-b": (CarrierB, map_carrier_b, "SIMULATED nested format 'Harbor TPA harbor.fnol/2' (fictional)"),
}
