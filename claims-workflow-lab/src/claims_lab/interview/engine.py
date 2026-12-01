"""Interview event engine: validate -> persist -> route -> decide the next action.

`process_event` is the single entry point for everything a caller does. It is
safe to replay: an event id seen before returns the stored result, and the
same id with different content is refused. Routing is re-evaluated after
every event, and an open escalation always wins over the question flow.
"""
from __future__ import annotations

import json
import sqlite3

from ..contract.models import EventEnvelope
from ..db import audit, new_id, now_iso, row, rows, upsert_task
from ..workbench.claims import (Conflict, Invalid, NotFound, add_fact, content_hash, create_claim, refresh,
                                validate_value)
from . import flow, handoff
from .interpret import low
from .rules import PRIORITY_RANK, RuleSet, evaluate, route_for

TERMINAL = ("stopped_by_caller", "completed", "closed_by_staff")


# ------------------------------------------------------------------ helpers
def _action(action: str, prompt: str, question_id: str | None = None, expects: str = "answer") -> dict:
    return {"action": action, "question_id": question_id, "prompt_text": prompt, "expects": expects, "audio_ref": None}


def _ask(q: flow.Question, prefix: str = "", action: str = "ask_question") -> dict:
    return _action(action, prefix + q.prompt, q.id, q.expects)


def _say(c: sqlite3.Connection, session_id: str, seq: int, text: str, event_id: str | None) -> None:
    c.execute("INSERT INTO turns(session_id, seq, speaker, text, at, event_id) VALUES (?,?,?,?,?,?)",
              (session_id, seq, "system", text, now_iso(), event_id))


def _open_escalations(c: sqlite3.Connection, session_id: str) -> list[dict]:
    return rows(c, "SELECT * FROM escalations WHERE session_id=? AND status='open' ORDER BY id", session_id)


def _raise(c: sqlite3.Connection, s: dict, rs: RuleSet, *, reason_code: str, category: str, priority: str,
           evidence: dict, event_id: str) -> bool:
    """Persist an escalation once per (session, reason). Later evidence is appended, never duplicated."""
    existing = row(c, "SELECT * FROM escalations WHERE session_id=? AND reason_code=?", s["id"], reason_code)
    if existing:
        ev = json.loads(existing["evidence_json"])
        if evidence not in ev:
            ev.append(evidence)
            c.execute("UPDATE escalations SET evidence_json=? WHERE id=?", (json.dumps(ev), existing["id"]))
        if existing["status"] == "dispositioned":
            # A new statement after a human cleared it is a new concern: reopen, keeping the old disposition in the audit trail.
            c.execute("UPDATE escalations SET status='open', raised_at=?, event_id=? WHERE id=?", (now_iso(), event_id, existing["id"]))
            audit(c, "escalation_reopened", "rules-engine", claim_id=s["claim_id"], session_id=s["id"], reason_code=reason_code,
                  previous_disposition=existing["disposition"], evidence=evidence)
            return True
        return False
    c.execute("INSERT INTO escalations(session_id, claim_id, reason_code, category, priority, rule_version, raised_at,"
              " event_id, evidence_json) VALUES (?,?,?,?,?,?,?,?,?)",
              (s["id"], s["claim_id"], reason_code, category, priority, rs.version, now_iso(), event_id, json.dumps([evidence])))
    audit(c, "escalation_raised", "rules-engine", claim_id=s["claim_id"], session_id=s["id"], reason_code=reason_code,
          category=category, priority=priority, rule_version=rs.version, evidence=evidence)
    upsert_task(c, s["claim_id"], f"escalation:{reason_code}", f"Review escalation {reason_code} ({priority})",
                f"Raised during interview {s['id']}. Evidence: {evidence.get('quote')!r}. Needs a documented human disposition.")
    return True


def _raise_system(c: sqlite3.Connection, s: dict, rs: RuleSet, key: str, event_id: str, quote: str) -> None:
    cond = rs.system_conditions[key]
    _raise(c, s, rs, reason_code=cond["reason_code"], category=cond["category"], priority=cond["priority"],
           evidence={"kind": "question_context", "ref": f"{s['id']}#system", "quote": quote}, event_id=event_id)


# ------------------------------------------------------------------ session start
def start_session(c: sqlite3.Connection, claimant_name: str | None, retain_audio: bool) -> dict:
    claim_id = create_claim(c, "interview", "voice-interview")
    sid = new_id("SES")
    ts = now_iso()
    first = _ask(flow.QUESTIONS[0])
    c.execute("INSERT INTO sessions(id, claim_id, state, question_id, counters_json, retain_audio, last_action_json,"
              " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
              (sid, claim_id, "active", "consent", "{}", int(retain_audio), json.dumps(first), ts, ts))
    if claimant_name and claimant_name.strip():
        add_fact(c, claim_id, "claimant_name", "known", claimant_name.strip(), source_kind="demo_setup", source_ref=sid,
                 origin_ref=sid, recorded_by="demo-setup",
                 evidence=[{"kind": "source_field", "ref": f"{sid}#demo-setup", "quote": claimant_name.strip()}],
                 note="fictional name typed on the demo start screen")
    _say(c, sid, 0, first["prompt_text"], None)
    audit(c, "interview_started", "voice-interview", claim_id=claim_id, session_id=sid, retain_audio=retain_audio)
    refresh(c, claim_id)
    return {"session_id": sid, "claim_id": claim_id, "next_action": first, "session_state": "active"}


# ------------------------------------------------------------------ validation
def validate_semantics(env: EventEnvelope) -> None:
    """Checks beyond JSON shape. An extraction that cannot point at the caller's
    own words is rejected outright - that is the gate any model output must pass."""
    p = env.payload
    text = low(p.transcript.text) if p.transcript else ""
    if env.event_type == "speech_failed":
        if p.failure is None:
            raise Invalid("speech_failed requires payload.failure")
        if p.answers or p.control:
            raise Invalid("speech_failed must not carry answers: a failed recognition is not a negative answer")
        return
    if env.event_type == "silence_detected":
        if p.transcript or p.answers or p.control:
            raise Invalid("silence_detected must not carry a transcript or answers")
        return
    if p.transcript is None:
        raise Invalid(f"{env.event_type} requires payload.transcript")
    if p.transcript.stt and p.transcript.stt.uncertain and p.answers:
        raise Invalid("answers must not be extracted from a transcript the recogniser flagged as uncertain")
    for a in p.answers:
        validate_value(a.field, a.state, a.value)
        quotes = [e.quote for e in a.evidence if e.kind == "transcript" and e.quote]
        if not quotes:
            raise Invalid(f"unsupported extraction for {a.field}: no transcript evidence supplied")
        for q in quotes:
            if low(q) not in text:
                raise Invalid(f"unsupported extraction for {a.field}: evidence quote {q!r} does not appear in the transcript")
    for cl in p.clarifications:
        for e in cl.evidence:
            if e.kind == "transcript" and e.quote and low(e.quote) not in text:
                raise Invalid(f"clarification evidence {e.quote!r} does not appear in the transcript")
    work = [a for a in p.answers if a.field in flow.WORK_STATUS_FIELDS]
    if env.event_type == "work_status_updated" and not work:
        raise Invalid("work_status_updated requires at least one work-status answer")
    if env.event_type == "claim_facts_updated" and not p.answers:
        raise Invalid("claim_facts_updated requires at least one answer")
    if env.event_type == "caller_control" and p.control is None:
        raise Invalid("caller_control requires payload.control")


# ------------------------------------------------------------------ main entry
def process_event(c: sqlite3.Connection, rs: RuleSet, env: EventEnvelope) -> dict:
    body = env.model_dump(mode="json")
    digest = content_hash(body)
    prior = row(c, "SELECT * FROM events WHERE event_id=?", env.event_id)
    if prior:
        if prior["content_hash"] != digest:
            raise Conflict(f"event_id {env.event_id} was already used with different content")
        result = json.loads(prior["result_json"])
        result["replayed"] = True
        return result
    s = row(c, "SELECT * FROM sessions WHERE id=?", env.session_id)
    if not s:
        raise NotFound(f"session {env.session_id} not found")
    validate_semantics(env)

    p = env.payload
    seq = env.turn_seq
    late = seq <= s["last_seq"]
    ref = f"{s['id']}#turn-{seq}"
    c.execute("INSERT INTO events(event_id, session_id, turn_seq, event_type, content_hash, envelope_json, received_at)"
              " VALUES (?,?,?,?,?,?,?)", (env.event_id, s["id"], seq, env.event_type, digest, json.dumps(body), now_iso()))
    if p.transcript:
        c.execute("INSERT INTO turns(session_id, seq, speaker, text, at, event_id, meta_json) VALUES (?,?,?,?,?,?,?)",
                  (s["id"], seq, "caller", p.transcript.text, env.occurred_at.isoformat(), env.event_id,
                   json.dumps({"input_mode": p.transcript.input_mode, "late": late,
                               "stt": p.transcript.stt.model_dump() if p.transcript.stt else None,
                               "audio_ref": p.transcript.audio_ref.model_dump() if p.transcript.audio_ref else None})))
    audit(c, "event_received", env.source.component, claim_id=s["claim_id"], session_id=s["id"], event_id=env.event_id,
          event_type=env.event_type, turn_seq=seq, late=late)

    # 1. routing rules - on every event, before anything else
    answers = [a.model_dump() for a in p.answers]
    signals = evaluate(rs, p.transcript.text if p.transcript else None, answers, ref)
    newly_raised = []
    for sig in signals:
        if sig["outcome"] == "triggered":
            if _raise(c, s, rs, reason_code=sig["reason_code"], category=sig["category"], priority=sig["priority"],
                      evidence={**sig["evidence"], "context": sig["context"]}, event_id=env.event_id):
                newly_raised.append(sig["reason_code"])
        elif sig["outcome"] == "noted":
            upsert_task(c, s["claim_id"], f"noted:{sig['reason_code']}",
                        f"Reviewer note: statement matched {sig['reason_code']} but was not escalated",
                        f"Context {sig['context']}. Caller said: {sig['evidence']['quote']!r}")
            audit(c, "statement_noted", "rules-engine", claim_id=s["claim_id"], session_id=s["id"],
                  reason_code=sig["reason_code"], context=sig["context"], quote=sig["evidence"]["quote"])

    # 2. facts - appended with the turn number, so a late event cannot overwrite a later correction
    applied = []
    for a in answers:
        newer = row(c, "SELECT MAX(observed_seq) AS m FROM facts WHERE claim_id=? AND field=? AND source_kind='interview'"
                       " AND source_ref=?", s["claim_id"], a["field"], s["id"])["m"]
        add_fact(c, s["claim_id"], a["field"], a["state"], a["value"], source_kind="interview", source_ref=s["id"],
                 origin_ref=env.event_id, recorded_by=env.source.component, evidence=a["evidence"],
                 observed_at=env.occurred_at.isoformat(), observed_seq=seq,
                 note=a.get("note") or ("recorded as uncertain" if a["certainty"] == "uncertain" else None))
        if newer is not None and newer > seq:
            applied.append({"field": a["field"], "applied": False,
                            "reason": f"kept in history only: a later turn ({newer}) already answered this"})
        else:
            applied.append({"field": a["field"], "applied": True,
                            "reason": "correction of an earlier answer" if newer is not None else "recorded"})
    if answers:
        refresh(c, s["claim_id"])

    # 3. next action
    counters = json.loads(s["counters_json"])
    pending = json.loads(s["pending_json"])
    state, question_id, action = _decide(c, rs, s, env, signals, newly_raised, late, counters, pending)

    open_esc = _open_escalations(c, s["id"])
    route, label = route_for([e["priority"] for e in open_esc])
    h = handoff.current(c, s["id"])
    result = {
        "schema_version": "1.0", "event_id": env.event_id, "session_id": s["id"], "claim_id": s["claim_id"],
        "replayed": False, "late": late, "applied_answers": applied,
        "routing": {"rule_version": rs.version, "route": route, "route_label": label, "signals": signals,
                    "open_escalations": [e["reason_code"] for e in open_esc]},
        "handoff": {"handoff_id": h["id"], "status": h["status"], "channel": "local_text_chat"} if h else None,
        "next_action": action, "session_state": state,
    }
    if not late or action["action"] in ("emergency_stop", "request_human_handoff"):
        _say(c, s["id"], seq, action["prompt_text"], env.event_id)
    c.execute("UPDATE sessions SET state=?, question_id=?, pending_json=?, counters_json=?, last_seq=?, last_action_json=?,"
              " updated_at=? WHERE id=?", (state, question_id, json.dumps(pending), json.dumps(counters),
                                           max(seq, s["last_seq"]), json.dumps(action), now_iso(), s["id"]))
    c.execute("UPDATE events SET result_json=? WHERE event_id=?", (json.dumps(result), env.event_id))
    return result


def _escalated(c: sqlite3.Connection, rs: RuleSet, s: dict, open_esc: list[dict], newly_raised: list[str],
               asked_again: bool, pending: dict) -> tuple[str, dict]:
    """An escalation is open: the routine interview does not continue."""
    top = max(open_esc, key=lambda e: PRIORITY_RANK[e["priority"]])
    reason = ", ".join(e["reason_code"] for e in open_esc)
    if s["state"] in ("active", "confirming", "clarifying_capacity"):
        pending["resume_state"] = "active"
    emergency = top["priority"] == "emergency"
    last = handoff.current(c, s["id"])
    is_open = bool(last and last["status"] in handoff.OPEN)
    if is_open or newly_raised or asked_again or last is None:
        h, created = handoff.request(c, s["id"], s["claim_id"], top["priority"], reason)
    else:
        h, created = last, False
    if emergency:
        rule = rs.by_code(top["reason_code"])
        text = rs.emergency_instructions[(rule.instruction if rule else None) or "medical"].strip()
        return "emergency", _action("emergency_stop", text, None, "none")
    if created:
        return "paused_escalated", _action("request_human_handoff", flow.HANDOFF_REQUESTED, None, "none")
    if h["status"] in ("timed_out", "failed"):
        return "paused_escalated", _action("wait_for_human", flow.HANDOFF_UNAVAILABLE, None, "none")
    return "paused_escalated", _action("wait_for_human", flow.HANDOFF_WAITING, None, "none")


def _decide(c, rs: RuleSet, s: dict, env: EventEnvelope, signals: list[dict], newly_raised: list[str], late: bool,
            counters: dict, pending: dict) -> tuple[str, str | None, dict]:
    p = env.payload
    state, qid = s["state"], s["question_id"]
    triggered = {x["reason_code"] for x in signals if x["outcome"] == "triggered"}
    last_action = json.loads(s["last_action_json"])

    def escalate(asked_again: bool = False):
        st, act = _escalated(c, rs, s, _open_escalations(c, s["id"]), newly_raised, asked_again, pending)
        return st, qid, act

    def bump(counter: str, condition: str, quote: str):
        counters[counter] = counters.get(counter, 0) + 1
        if counters[counter] >= rs.system_conditions[condition]["threshold"]:
            _raise_system(c, s, rs, condition, env.event_id, quote)
            newly_raised.append(rs.system_conditions[condition]["reason_code"])
            return True
        return False

    open_esc = _open_escalations(c, s["id"])
    if any(e["priority"] == "emergency" for e in open_esc):      # emergencies override everything, in any state
        return escalate()
    if "WITHDRAWAL_STOP" in triggered:                           # honour "stop" immediately
        upsert_task(c, s["claim_id"], "followup:caller_stopped", "Caller stopped the automated interview - follow up",
                    "The interview is incomplete. The system has not scheduled any contact.")
        audit(c, "interview_stopped_by_caller", "voice-interview", claim_id=s["claim_id"], session_id=s["id"])
        return "stopped_by_caller", qid, _action("end_interview", flow.STOPPED, None, "none")
    if state in TERMINAL:
        return state, qid, _action("end_interview", flow.ENDED, None, "none")
    if open_esc:
        return escalate(asked_again="HUMAN_REQUESTED" in triggered)
    if late:                                                     # recorded above; the conversation has moved on
        return state, qid, last_action

    if state == "paused_speech_failure":
        state = pending.pop("resume_state", "active")
    q = flow.BY_ID[qid]

    if env.event_type == "speech_failed":
        if bump("speech_fail", "repeated_speech_failure", f"speech processing failed: {p.failure.error}"):
            return escalate()
        pending["resume_state"] = state
        audit(c, "speech_failure", env.source.component, claim_id=s["claim_id"], session_id=s["id"],
              stage=p.failure.stage, error=p.failure.error)
        return "paused_speech_failure", qid, _action("pause_speech_failure", flow.SPEECH_FAILURE, qid, last_action["expects"])
    counters["speech_fail"] = 0

    if env.event_type == "silence_detected":
        if bump("silence", "no_response", "no speech detected after repeated prompts"):
            return escalate()
        prefix = flow.SILENCE[min(counters["silence"], len(flow.SILENCE)) - 1]
        return state, qid, {**last_action, "action": "repeat_question",
                            "prompt_text": prefix + _strip_prefix(last_action["prompt_text"])}
    counters["silence"] = 0

    def unclear(prefix: str, quote: str):
        if bump("unclear", "unresolved_answer", quote):
            return escalate()
        return state, qid, {**last_action, "action": "clarify_answer",
                            "prompt_text": prefix + _strip_prefix(last_action["prompt_text"])}

    if p.control == "repeat":
        return state, qid, {**last_action, "action": "repeat_question"}
    if p.transcript and p.transcript.stt and p.transcript.stt.uncertain:
        return unclear(flow.UNCLEAR, f"recogniser flagged the transcript as uncertain: {p.transcript.text!r}")
    capacity = next((cl for cl in p.clarifications if cl.topic == "work_capacity"), None)
    if capacity:
        if bump("unclear", "unresolved_answer", "could not establish whether the caller can or cannot work"):
            return escalate()
        return "clarifying_capacity", qid, _action("clarify_answer", flow.CAPACITY_CLARIFY, "work_capacity", "yes_no")
    if p.clarifications:
        return unclear("I heard two different things. ", p.clarifications[0].reason)

    answered = {a.field: a for a in p.answers}

    def advance(prefix: str = ""):
        counters["unclear"] = 0
        nq = flow.next_question(qid)
        if nq is None:
            audit(c, "interview_completed", "voice-interview", claim_id=s["claim_id"], session_id=s["id"])
            return "completed", qid, _action("end_interview", flow.CLOSING, None, "none")
        return "active", nq.id, _ask(nq, prefix)

    def confirm(a) -> tuple[str, str, dict]:
        counters["unclear"] = 0
        pending["confirm_field"] = a.field
        text = f"I heard that {flow.readback(a.field, a.state, a.value)}. Is that right?"
        return "confirming", qid, _action("confirm_answer", text, qid, "yes_no")

    if state == "clarifying_capacity":
        if "able_to_work" in answered:        # "no" would already have escalated via the rules
            counters["unclear"] = 0
            return "active", qid, _ask(q, "Thank you. ")
        return unclear(flow.NOT_UNDERSTOOD, "work-capacity clarification not answered")

    if state == "confirming":
        field = pending.get("confirm_field")
        if field in answered:                 # caller restated the answer: treat as a correction and confirm again
            audit(c, "answer_corrected_by_caller", "voice-interview", claim_id=s["claim_id"], session_id=s["id"], field=field)
            return confirm(answered[field])
        if p.control == "yes":
            audit(c, "answer_confirmed_by_caller", "voice-interview", claim_id=s["claim_id"], session_id=s["id"],
                  field=field, turn_seq=env.turn_seq)
            pending.pop("confirm_field", None)
            return advance()
        if p.control == "no":
            # the read-back was wrong: withdraw it explicitly rather than leave a rejected value current
            add_fact(c, s["claim_id"], field, "unknown", None, source_kind="interview", source_ref=s["id"],
                     origin_ref=env.event_id, recorded_by="voice-interview", observed_seq=env.turn_seq,
                     evidence=[{"kind": "transcript", "ref": f"{s['id']}#turn-{env.turn_seq}", "quote": p.transcript.text}],
                     note="caller rejected the read-back; previous value withdrawn")
            refresh(c, s["claim_id"])
            audit(c, "answer_rejected_by_caller", "voice-interview", claim_id=s["claim_id"], session_id=s["id"], field=field)
            pending.pop("confirm_field", None)
            counters["unclear"] = 0
            return "active", qid, _ask(q, "Okay, let's try that again. ")
        return unclear("Please answer yes or no. ", "confirmation not answered with yes or no")

    # state == active
    if q.id == "consent":
        if p.control == "yes":
            return advance()
        if p.control == "no":
            _raise(c, s, rs, reason_code="HUMAN_REQUESTED", category="human_request_or_withdrawal", priority="review",
                   evidence={"kind": "transcript", "ref": f"{s['id']}#turn-{env.turn_seq}",
                             "quote": f"declined the automated questions: {p.transcript.text!r}"}, event_id=env.event_id)
            newly_raised.append("HUMAN_REQUESTED")
            return escalate()
        return unclear("Please answer yes or no. ", "consent not answered with yes or no")
    if q.primary_field in answered:
        a = answered[q.primary_field]
        return confirm(a) if q.confirm else advance()
    return unclear(flow.NOT_UNDERSTOOD, f"no usable answer to question {q.id}: {p.transcript.text if p.transcript else ''!r}")


_PREFIXES = flow.SILENCE + [flow.UNCLEAR, flow.NOT_UNDERSTOOD, "Please answer yes or no. ", "I heard two different things. ",
                            "Okay, let's try that again. ", "Thank you. "]


def _strip_prefix(text: str) -> str:
    changed = True
    while changed:
        changed = False
        for pre in _PREFIXES:
            if text.startswith(pre):
                text, changed = text[len(pre):], True
    return text


# ------------------------------------------------------------------ human disposition
def dispose(c: sqlite3.Connection, escalation_id: int, reviewer: str, disposition: str, note: str) -> dict:
    """Only this - a named person's documented decision - clears an escalation."""
    e = row(c, "SELECT * FROM escalations WHERE id=?", escalation_id)
    if not e:
        raise NotFound(f"escalation {escalation_id} not found")
    if e["status"] != "open":
        raise Conflict("escalation already has a disposition")
    c.execute("UPDATE escalations SET status='dispositioned', disposition=?, disposition_note=?, disposition_by=?,"
              " disposition_at=? WHERE id=?", (disposition, note, reviewer, now_iso(), escalation_id))
    audit(c, "escalation_dispositioned", reviewer, claim_id=e["claim_id"], session_id=e["session_id"],
          reason_code=e["reason_code"], disposition=disposition, note=note)
    c.execute("UPDATE tasks SET status='done', closed_at=?, closed_by=? WHERE claim_id=? AND task_key=? AND status='open'",
              (now_iso(), reviewer, e["claim_id"], f"escalation:{e['reason_code']}"))
    s = row(c, "SELECT * FROM sessions WHERE id=?", e["session_id"])
    remaining = _open_escalations(c, s["id"])
    new_state = s["state"]
    if not remaining and s["state"] in ("paused_escalated", "emergency"):
        all_resume = all(x["disposition"] == "resume_automation_approved" for x in
                         rows(c, "SELECT disposition FROM escalations WHERE session_id=?", s["id"]))
        if all_resume:
            q = flow.BY_ID[s["question_id"]]
            action = _ask(q, "A staff member has reviewed this and the automated questions can continue. ")
            new_state = "active"
            _say(c, s["id"], s["last_seq"], action["prompt_text"], None)
            audit(c, "interview_resumed_by_staff", reviewer, claim_id=e["claim_id"], session_id=s["id"])
        else:
            action = _action("end_interview", "A staff member has taken over this report. The automated questions will not continue.",
                             None, "none")
            new_state = "closed_by_staff"
            _say(c, s["id"], s["last_seq"], action["prompt_text"], None)
        c.execute("UPDATE sessions SET state=?, last_action_json=?, counters_json='{}', pending_json='{}', updated_at=? WHERE id=?",
                  (new_state, json.dumps(action), now_iso(), s["id"]))
    return {"escalation_id": escalation_id, "status": "dispositioned", "session_state": new_state,
            "remaining_open": [x["reason_code"] for x in remaining]}


def session_view(c: sqlite3.Connection, session_id: str, staff: bool = False) -> dict:
    s = row(c, "SELECT * FROM sessions WHERE id=?", session_id)
    if not s:
        raise NotFound(f"session {session_id} not found")
    h = handoff.current(c, session_id)
    open_esc = _open_escalations(c, session_id)
    route, label = route_for([e["priority"] for e in open_esc])
    view = {
        "session_id": s["id"], "claim_id": s["claim_id"], "session_state": s["state"], "question_id": s["question_id"],
        "retain_audio": bool(s["retain_audio"]), "last_seq": s["last_seq"],
        "next_action": json.loads(s["last_action_json"]),
        "turns": rows(c, "SELECT seq, speaker, text, at FROM turns WHERE session_id=? ORDER BY id", session_id),
        "route": route, "route_label": label,
        "handoff": None,
    }
    if h:
        view["handoff"] = {"handoff_id": h["id"], "status": h["status"], "priority": h["priority"],
                           "accepted_by": h["accepted_by"], "channel": "local_text_chat",
                           "messages": rows(c, "SELECT id, sender, sender_id, text, at FROM messages WHERE handoff_id=? ORDER BY id", h["id"])}
    if staff:
        view["escalations"] = [dict(e, evidence=json.loads(e["evidence_json"])) for e in
                               rows(c, "SELECT * FROM escalations WHERE session_id=? ORDER BY id", session_id)]
    return view
