"""Shared, versioned JSON contract used by both workflows.

Workflow A (workbench) and Workflow B (voice interview) only talk to each
other through these models. JSON carries transcripts, structured facts,
actions and *references* to audio - never raw audio.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"

# --------------------------------------------------------------------------
# Canonical claim model
# --------------------------------------------------------------------------
# kind: text | date | tri (true / false / explicitly unknown) | enum
FIELD_SPECS: dict[str, dict[str, Any]] = {
    "claimant_name": {"kind": "text", "label": "Worker name"},
    "employer_name": {"kind": "text", "label": "Employer"},
    "policy_number": {"kind": "text", "label": "Policy number"},
    "jurisdiction_state": {"kind": "text", "label": "Jurisdiction (state)"},
    "date_of_injury": {"kind": "date", "label": "Date of injury"},
    "date_reported": {"kind": "date", "label": "Date reported to employer"},
    "incident_description": {"kind": "text", "label": "What happened"},
    "body_part": {"kind": "text", "label": "Body part"},
    "injury_description": {"kind": "text", "label": "Injury as described (not a diagnosis)"},
    "treatment_received": {"kind": "tri", "label": "Treatment already received"},
    "treatment_level": {
        "kind": "enum", "label": "Treatment setting",
        "values": ["none", "first_aid", "clinic_or_urgent_care", "emergency_room",
                   "hospital_observation", "inpatient_admission"],
    },
    "missed_work": {"kind": "tri", "label": "Missed scheduled work"},
    "able_to_work": {"kind": "tri", "label": "Currently able to work"},
    "paid_leave_used": {"kind": "tri", "label": "Paid leave / continued pay while away"},
    "reduced_hours": {"kind": "tri", "label": "Reduced hours or earnings"},
    "restrictions": {"kind": "tri", "label": "Work restrictions"},
    "restrictions_detail": {"kind": "text", "label": "Restriction details"},
    "modified_duty_available": {"kind": "tri", "label": "Modified duty available"},
    "outstanding_information": {"kind": "text", "label": "Outstanding information"},
}
FieldName = Literal[
    "claimant_name", "employer_name", "policy_number", "jurisdiction_state",
    "date_of_injury", "date_reported", "incident_description", "body_part",
    "injury_description", "treatment_received", "treatment_level", "missed_work",
    "able_to_work", "paid_leave_used", "reduced_hours", "restrictions",
    "restrictions_detail", "modified_duty_available", "outstanding_information",
]
# Shown as "missing information" until some source supplies them.
REQUIRED_FIELDS = ["claimant_name", "employer_name", "date_of_injury", "incident_description",
                   "body_part", "treatment_received", "missed_work", "restrictions"]
# Must be *known* (not merely "unknown") before a reviewer may approve submission.
CORE_FIELDS = ["claimant_name", "employer_name", "date_of_injury", "incident_description"]

FactState = Literal["known", "unknown"]
SourceKind = Literal["form", "sim_carrier_a", "sim_carrier_b", "interview", "demo_setup", "reviewer"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DateValue(Strict):
    """A normalised date that never claims more precision than the source gave."""
    value: str | None = Field(None, description="ISO date, truncated to the stated precision "
                                                "(2026-11-03, 2026-11 or 2026). None when unresolved.")
    precision: Literal["day", "month", "year", "no_year", "relative_unresolved"]
    raw: str = Field(description="Exactly what the source said")


class Evidence(Strict):
    kind: Literal["transcript", "source_field", "reviewer_note", "question_context"]
    ref: str = Field(description="Where it came from: 'SES-..#turn-4', a JSON pointer such as '/doi', or a reviewer id")
    quote: str | None = Field(None, description="Verbatim supporting text")


class FactView(Strict):
    fact_id: int
    field: str
    state: FactState
    value: Any = None
    source_kind: SourceKind
    source_ref: str
    origin_ref: str | None = None
    observed_seq: int = 0
    observed_at: str
    recorded_at: str
    recorded_by: str
    evidence: list[Evidence] = []
    note: str | None = None


class FieldView(Strict):
    field: str
    label: str
    kind: str
    status: Literal["known", "unknown", "not_provided", "conflict"]
    value: Any = None
    current_fact_id: int | None = None
    history: list[FactView] = []


# --------------------------------------------------------------------------
# Interview events (voice module -> server)
# --------------------------------------------------------------------------
class ComponentVersion(Strict):
    component: str = Field(examples=["voice-gateway"])
    version: str = Field(examples=["0.1.0"])
    stt_model: str | None = Field(None, examples=["faster-whisper small.en int8"])
    interpreter: str | None = Field(None, examples=["deterministic-patterns 1"])


class AudioRef(Strict):
    """Reference to audio held outside claim JSON."""
    kind: Literal["caller_audio_not_retained", "caller_audio_retained", "synthetic_fixture", "synthesized_prompt"]
    url: str | None = None
    sha256: str | None = None
    duration_ms: int | None = None
    media_type: str | None = None
    engine: str | None = None
    voice: str | None = None


class SttInfo(Strict):
    engine: str
    model: str
    avg_logprob: float | None = Field(None, description="Reported by the recogniser; not a calibrated confidence")
    no_speech_prob: float | None = None
    uncertain: bool = Field(False, description="True when the recogniser's own thresholds flag the result")
    low_probability_words: list[str] = []


class Transcript(Strict):
    text: str
    input_mode: Literal["microphone", "fixture_audio", "text_fallback", "api"]
    stt: SttInfo | None = None
    audio_ref: AudioRef | None = None


class ExtractedAnswer(Strict):
    field: FieldName
    state: FactState
    value: Any = None
    certainty: Literal["stated", "uncertain"] = "stated"
    evidence: list[Evidence] = Field(min_length=1)
    note: str | None = None


class Clarification(Strict):
    topic: Literal["work_capacity", "contradiction", "date"]
    reason: str
    evidence: list[Evidence] = Field(min_length=1)


class Failure(Strict):
    stage: Literal["speech_to_text", "interpretation", "audio_decode"]
    error: str


class EventPayload(Strict):
    question_id: str | None = Field(None, description="The question the caller was answering")
    transcript: Transcript | None = None
    answers: list[ExtractedAnswer] = []
    control: Literal["yes", "no", "repeat"] | None = None
    clarifications: list[Clarification] = []
    failure: Failure | None = None
    interrupted_prompt: bool = Field(False, description="Caller started speaking while a prompt was playing")


EventType = Literal[
    "work_status_updated",   # answers about absence, hours, restrictions, capacity
    "claim_facts_updated",   # any other extracted answers
    "caller_control",        # yes / no / repeat
    "utterance_captured",    # speech heard, nothing usable extracted
    "silence_detected",
    "speech_failed",
]


class EventEnvelope(Strict):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    event_id: str = Field(min_length=8, max_length=80)
    session_id: str
    event_type: EventType
    turn_seq: int = Field(ge=1, description="Order of the caller turn in the session, assigned by the sender")
    occurred_at: datetime
    source: ComponentVersion
    payload: EventPayload


# --------------------------------------------------------------------------
# Routing and next action (server -> voice module)
# --------------------------------------------------------------------------
Priority = Literal["note", "review", "urgent", "emergency"]
Route = Literal[
    "potentially_medical_only_pending_review",  # nothing raised so far; NOT a classification
    "human_review",
    "urgent_human_review",
    "possible_emergency",
]


class SignalContext(Strict):
    negated: bool = False
    subject: Literal["caller", "third_party"] = "caller"
    timing: Literal["current", "historical"] = "current"
    certainty: Literal["stated", "suspected"] = "stated"


class Signal(Strict):
    reason_code: str
    category: str
    priority: Priority
    outcome: Literal["triggered", "noted", "not_asserted"]
    context: SignalContext
    evidence: Evidence


class RoutingResult(Strict):
    rule_version: str
    route: Route
    route_label: str
    signals: list[Signal] = []
    open_escalations: list[str] = []


class NextAction(Strict):
    action: Literal[
        "ask_question", "confirm_answer", "clarify_answer", "repeat_question",
        "request_human_handoff", "wait_for_human", "emergency_stop",
        "pause_speech_failure", "end_interview",
    ]
    question_id: str | None = None
    prompt_text: str
    expects: Literal["answer", "yes_no", "none"] = "answer"
    audio_ref: AudioRef | None = None


class AppliedAnswer(Strict):
    field: str
    applied: bool
    reason: str


class HandoffRef(Strict):
    handoff_id: str
    status: Literal["requested", "waiting", "accepted", "active", "completed", "failed", "timed_out"]
    channel: Literal["local_text_chat"] = "local_text_chat"


class EventResult(Strict):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    event_id: str
    session_id: str
    claim_id: str
    replayed: bool = False
    late: bool = Field(False, description="Arrived after a later turn had already been processed")
    applied_answers: list[AppliedAnswer] = []
    routing: RoutingResult
    handoff: HandoffRef | None = None
    next_action: NextAction
    session_state: str


# --------------------------------------------------------------------------
# Intake (Workflow A inbound)
# --------------------------------------------------------------------------
class FormReport(Strict):
    """Report typed into the workbench form or posted as JSON. Blank means
    'not provided'; the literal string 'unknown' means the reporter does not know."""
    source_record_id: str | None = Field(None, description="Caller-supplied reference; generated when absent")
    claimant_name: str | None = None
    employer_name: str | None = None
    policy_number: str | None = None
    jurisdiction_state: str | None = None
    date_of_injury: str | None = Field(None, description="ISO date preferred; free text is preserved and flagged")
    date_reported: str | None = None
    incident_description: str | None = None
    body_part: str | None = None
    injury_description: str | None = None
    treatment_received: Literal["yes", "no", "unknown", ""] | None = None
    treatment_level: str | None = None
    missed_work: Literal["yes", "no", "unknown", ""] | None = None
    reduced_hours: Literal["yes", "no", "unknown", ""] | None = None
    restrictions: Literal["yes", "no", "unknown", ""] | None = None
    restrictions_detail: str | None = None
    outstanding_information: str | None = None


class IntakeResult(Strict):
    claim_id: str
    submission_id: str
    duplicate: bool = Field(description="True when this exact payload was already received from this source")
    facts_recorded: int
    issues: list[str] = []
    unmapped_keys: list[str] = []
    open_discrepancies: list[str] = []
    policy_lookup: str


# --------------------------------------------------------------------------
# Review and delivery
# --------------------------------------------------------------------------
class Correction(Strict):
    field: FieldName
    state: FactState
    value: Any = None
    note: str = Field(min_length=3, description="Why the reviewer changed or accepted this")


class ResolveDiscrepancy(Strict):
    accept_fact_id: int | None = None
    state: FactState | None = None
    value: Any = None
    note: str = Field(min_length=3)


class Approval(Strict):
    confirm: Literal[True] = Field(description="Must be literally true: approval is an explicit act")
    note: str = Field(min_length=3)


class Disposition(Strict):
    disposition: Literal["handled_by_staff", "resume_automation_approved", "no_action_needed"]
    note: str = Field(min_length=3)


class DeliveryStatus(Strict):
    delivery_id: str
    claim_id: str
    status: Literal["pending", "in_progress", "retry_scheduled", "delivered",
                    "failed_exhausted", "failed_rejected"]
    attempts: int
    max_attempts: int
    idempotency_key: str
    receipt: dict | None = None
    last_error: str | None = None
    next_attempt_at: str | None = None
    history: list[dict] = []


CONTRACT_MODELS = [EventEnvelope, EventResult, FormReport, IntakeResult, Correction,
                   ResolveDiscrepancy, Approval, Disposition, DeliveryStatus, FieldView, DateValue]
