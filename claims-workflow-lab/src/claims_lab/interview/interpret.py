"""Conversation interpretation: transcript text -> structured answers with evidence.

This demo uses a deterministic pattern interpreter, not a language model. It is
kept behind the same gate a model would have to pass: its output is a
contract payload whose every answer must quote the transcript, and the server
re-validates that (see engine.validate_semantics). Caller speech is only ever
*data* here - nothing in this module can change routing or system behaviour.

The interpreter never fills gaps: no answer is produced when the caller did
not give one, and "I don't know" becomes an explicit unknown.
"""
from __future__ import annotations

import re

from ..workbench.intake import MONTHS, _valid
from .flow import BY_ID, CAPACITY_CLARIFY, WORK_STATUS_FIELDS
from .rules import clauses

INTERPRETER_VERSION = "deterministic-patterns 1"

YES = re.compile(r"^(yes|yeah|yep|yup|correct|that's (right|correct)|that is (right|correct)|right|sure|affirmative|i (did|have|do|am|would)|please do|go ahead|okay|ok)\b")
NO = re.compile(r"^(no|nope|nah|not really|incorrect|wrong|that's (wrong|not right|incorrect|not correct)|that is (wrong|not right|incorrect|not correct)|i (did not|didn't|have not|haven't|do not|don't|am not|would not))\b")
UNKNOWN = re.compile(r"\b(i (don't|do not) know|i'm not sure|i am not sure|not sure|no idea|(can't|cannot|don't|do not) (remember|recall)|unsure)\b")
REPEAT = re.compile(r"\b(repeat|say that again|say it again|what was the question|(didn't|did not) (hear|catch)|come again|pardon|one more time)\b")
NEG = re.compile(r"\b(not|no|never|without|don't|didn't|doesn't|haven't|hasn't|hadn't|wasn't|weren't|isn't|aren't|won't)\b")

MISSED = re.compile(r"miss(ed|ing)? (\w+ ){0,3}(shifts?|work|days?|time)|left (work )?early|called (out|off|in sick)|"
                    r"(took|taken|kept|put) me (off|out)( of)? work|\boff work\b|out (of work )?until|(been|gone) back")
WORKED = re.compile(r"(working|worked) (every|my (normal|regular|usual)|as usual|full|all my)|finished my shift|"
                    r"(went|gone|going) (right |straight )?back to work|back at work|kept working|haven't missed|have not missed")
PAID_LEAVE = re.compile(r"\b(pto|paid time off)\b|vacation (days?|time|hours)|sick (leave|days?|time|pay)|personal days?|"
                        r"salary continuation|(paying|paid) me (while|to stay|at home|even though)")
CAPACITY = re.compile(r"\bi (can't|cannot|can not|can) (\w+ ){0,2}(work|return|go back|do my job)\b")
REDUCED = re.compile(r"half[- ]days?|(fewer|less|reduced|shorter) (hours|shifts)|cut (my )?(hours|shifts)|smaller pay ?check|(less|lower) pay")
RESTRICT = re.compile(r"(light|restricted|modified|limited|desk) duty|restrictions?|no (heavy )?lifting|"
                      r"(can't|cannot|not allowed to|not supposed to) (lift|bend|stand|drive|climb)")
NO_MOD_DUTY = re.compile(r"no (light|modified|restricted) duty|(can't|cannot|couldn't|won't) accommodate|sent me home")

BODY_PARTS = ["lower back", "upper back", "back", "shoulder", "knee", "ankle", "wrist", "hand", "finger", "thumb",
              "elbow", "neck", "head", "foot", "leg", "arm", "hip", "eye", "toe", "chest", "ribs", "face"]
TREATMENT_LEVELS = [
    ("inpatient_admission", re.compile(r"\badmitted\b(?! (to|into|in) (the )?(er|emergency))|inpatient|\bicu\b|intensive care")),
    ("hospital_observation", re.compile(r"observation")),
    ("emergency_room", re.compile(r"emergency (room|department)|\ber\b")),
    ("clinic_or_urgent_care", re.compile(r"urgent care|clinic|doctor|physician|occupational health|walk[- ]in")),
    ("first_aid", re.compile(r"first aid|ice pack|bandage|band[- ]aid")),
]
ORDINALS = {w: i + 1 for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
    "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth twenty-first twenty-second twenty-third "
    "twenty-fourth twenty-fifth twenty-sixth twenty-seventh twenty-eighth twenty-ninth thirtieth thirty-first".split())}
_MONTH = "|".join(MONTHS)
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?|" + "|".join(sorted(ORDINALS, key=len, reverse=True))
DATE_MD = re.compile(rf"\b({_MONTH}) (?:the )?({_DAY})\b(?:,? (?:of )?(\d{{4}}))?")
DATE_DM = re.compile(rf"\b(?:the )?({_DAY}) of ({_MONTH})\b(?:,? (?:of )?(\d{{4}}))?")
DATE_NUM = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
DATE_REL = re.compile(r"\b(yesterday|today|this morning|last night|last (week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
                      r"(\w+) (days?|weeks?) ago|on (monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b")
EMPLOYER_LEAD = re.compile(r"^(i work (for|at)|i'm (employed )?(with|at|by)|i am (employed )?(with|at|by)|my employer is|"
                           r"it's( called)?|it is( called)?|the company is|the name is|they're called|that would be|that's|"
                           r"the employer is|employer is)\s+", re.I)
LEAD_YN = re.compile(r"^(yes|yeah|yep|no|nope|nah|correct|right|incorrect|wrong)\b[,.!]?\s*", re.I)


def low(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip()


def _negated(clause: str, start: int) -> bool:
    return bool(NEG.search(" ".join(clause[:start].split()[-6:])))


def parse_spoken_date(text: str) -> tuple[dict, str] | None:
    """Return (DateValue dict, quoted text) or None. Never supplies a missing year or day."""
    t = low(text)
    m = DATE_NUM.search(t)
    if m and _valid(int(m[3]), int(m[1]), int(m[2])):
        return ({"value": f"{int(m[3]):04d}-{int(m[1]):02d}-{int(m[2]):02d}", "precision": "day", "raw": m[0]}, m[0])
    for rx, mi, di in ((DATE_MD, 1, 2), (DATE_DM, 2, 1)):
        m = rx.search(t)
        if not m:
            continue
        g = m.groups()
        month = MONTHS[g[mi - 1]]
        day_txt = g[di - 1]
        day = ORDINALS.get(day_txt) or int(re.match(r"\d+", day_txt)[0])
        year = g[-1]
        if year and _valid(int(year), month, day):
            return ({"value": f"{int(year):04d}-{month:02d}-{day:02d}", "precision": "day", "raw": m[0]}, m[0])
        if not year and 1 <= day <= 31:
            return ({"value": None, "precision": "no_year", "raw": m[0]}, m[0])
    m = DATE_REL.search(t)
    if m:
        return ({"value": None, "precision": "relative_unresolved", "raw": m[0]}, m[0])
    return None


def interpret(text: str, question_id: str | None, action: str, ref: str,
              low_probability_words: list[str] | None = None) -> dict:
    """Build the contract payload fields for one caller utterance."""
    t = low(text)
    answers: dict[str, dict] = {}
    clarifications: list[dict] = []
    control = None
    q = BY_ID.get(question_id or "")
    confirming = action == "confirm_answer"

    def ev(quote: str, with_question: bool = False) -> list[dict]:
        e = [{"kind": "transcript", "ref": ref, "quote": quote}]
        if with_question and q:
            e.append({"kind": "question_context", "ref": f"question:{q.id}", "quote": q.prompt})
        return e

    def put(field: str, state: str, value, quote: str, *, certainty="stated", note=None, with_question=False) -> None:
        answers[field] = {"field": field, "state": state, "value": value, "certainty": certainty,
                          "evidence": ev(quote, with_question), "note": note}

    if not t:
        return {"event_type": "utterance_captured", "answers": [], "control": None, "clarifications": []}
    if REPEAT.search(t):
        return {"event_type": "caller_control", "answers": [], "control": "repeat", "clarifications": []}

    # ---- work-status statements are listened for on every turn, so corrections are caught
    pos = neg = paid = None
    for c in clauses(text):
        m = MISSED.search(c)
        if m:
            # "haven't been back" asserts absence; "have not missed work" denies it
            negd = _negated(c, m.start())
            absent = negd if m.group(0) in ("been back", "gone back") else not negd
            if absent:
                pos = pos or c
            else:
                neg = neg or c
        elif WORKED.search(c):
            neg = neg or c
        m = PAID_LEAVE.search(c)
        if m and not _negated(c, m.start()):
            paid = paid or c
        m = REDUCED.search(c)
        if m and not _negated(c, m.start()):
            put("reduced_hours", "known", True, c)
        m = RESTRICT.search(c)
        if m and not _negated(c, m.start()):
            put("restrictions", "known", True, c)
            put("restrictions_detail", "known", c, c)
        elif m and q and q.id == "restrictions" and "restrictions" not in answers and not NO_MOD_DUTY.search(c):
            put("restrictions", "known", False, c)
        m = NO_MOD_DUTY.search(c)
        if m:
            put("modified_duty_available", "known", False, c)
    if paid:
        put("paid_leave_used", "known", True, paid)
    if pos and neg:
        clarifications.append({"topic": "contradiction", "reason": "statement both asserts and denies missed work",
                               "evidence": ev(pos) + ev(neg)})
    elif pos:
        put("missed_work", "known", True, pos)
    elif neg and paid:
        put("missed_work", "unknown", None, neg, certainty="uncertain",
            note="caller said no missed work but also described paid leave; needs a person to clarify")
    elif neg:
        put("missed_work", "known", False, neg)

    m = CAPACITY.search(t) if question_id != "work_capacity" else None
    if m:
        word = m.group(1)
        heard_badly = any(w.strip(" .,").lower() in ("can", "can't", "cannot") for w in (low_probability_words or []))
        if word == "can" or heard_badly:
            # "can" and "can't" are easily confused by a recogniser; never accept a bare "can work"
            clarifications.append({"topic": "work_capacity", "reason": "'can work' and 'cannot work' are easily confused"
                                   + (" (recogniser reported low probability for this word)" if heard_badly else ""),
                                   "evidence": ev(m.group(0))})
        else:
            put("able_to_work", "known", False, m.group(0))

    # ---- yes / no / don't know, read in the context of the current question
    yes, no = bool(YES.search(t)), bool(NO.search(t))
    rest = LEAD_YN.sub("", text.strip()).strip() if (yes or no) else text.strip()
    if question_id == "work_capacity":
        # answering the explicit "are you able to work right now?" clarification
        if yes != no:
            word = (YES if yes else NO).search(t).group(0)
            answers["able_to_work"] = {
                "field": "able_to_work", "state": "known", "value": yes, "certainty": "stated", "note": None,
                "evidence": [{"kind": "transcript", "ref": ref, "quote": word},
                             {"kind": "question_context", "ref": "question:work_capacity", "quote": CAPACITY_CLARIFY}]}
        elif re.search(r"\b(cannot|can't|can not|unable)\b", t):
            put("able_to_work", "known", False, re.search(r"\b(cannot|can't|can not|unable)\b", t).group(0))
    elif confirming or (q and q.id == "consent"):
        if yes != no:
            control = "yes" if yes else "no"
    elif q and q.expects == "yes_no" and q.primary_field and q.primary_field not in answers and not clarifications:
        word = (YES if yes else NO).search(t).group(0) if (yes != no) else None
        if word:
            if q.primary_field == "missed_work" and no and paid:
                put("missed_work", "unknown", None, word, certainty="uncertain", with_question=True,
                    note="caller said no but also described paid leave; needs a person to clarify")
            else:
                put(q.primary_field, "known", yes, word, with_question=True)
        elif UNKNOWN.search(t):
            put(q.primary_field, "unknown", None, UNKNOWN.search(t).group(0), with_question=True)

    # ---- free-text answers for the question being asked (or being corrected)
    if q and rest and not (confirming and control == "yes"):
        rl = low(rest)
        if q.id == "employer_name":
            if UNKNOWN.search(rl):
                put("employer_name", "unknown", None, UNKNOWN.search(rl).group(0), with_question=True)
            else:
                name = EMPLOYER_LEAD.sub("", rest).strip(" .,!?")
                if name and len(name.split()) <= 7:
                    put("employer_name", "known", name, name, with_question=True)
        elif q.id == "date_of_injury":
            parsed = parse_spoken_date(rest)
            if parsed:
                put("date_of_injury", "known", parsed[0], parsed[1], with_question=True)
            elif UNKNOWN.search(rl):
                put("date_of_injury", "unknown", None, UNKNOWN.search(rl).group(0), with_question=True)
        elif q.id == "incident_description" and len(rl.split()) >= 3:
            put("incident_description", "known", rest.strip(), rest.strip(), with_question=True)
        elif q.id == "body_part":
            found = next((b for b in BODY_PARTS if re.search(rf"\b{b}s?\b", rl)), None)
            if found:
                put("body_part", "known", found, found, with_question=True)
                put("injury_description", "known", rest.strip(), rest.strip(), with_question=True)
        elif q.id == "treatment":
            level = next((name for name, rx in TREATMENT_LEVELS if rx.search(rl) and not _negated(rl, rx.search(rl).start())), None)
            if level:
                put("treatment_received", "known", True, rx_quote(rl, level), with_question=True)
                put("treatment_level", "known", level, rx_quote(rl, level), with_question=True)
            elif UNKNOWN.search(rl):
                put("treatment_received", "unknown", None, UNKNOWN.search(rl).group(0), with_question=True)
        elif q.id == "outstanding":
            put("outstanding_information", "known", rest.strip(), rest.strip(), with_question=True)
    if q and q.id == "treatment" and "treatment_received" not in answers and yes != no:
        word = (YES if yes else NO).search(t).group(0)
        put("treatment_received", "known", yes, word, with_question=True)
        if no:
            put("treatment_level", "known", "none", word, with_question=True)
    if q and q.id == "outstanding" and "outstanding_information" not in answers and (no or re.fullmatch(r"(nothing|none|no thanks?)\W*", t)):
        put("outstanding_information", "known", "Caller reported nothing further", t.strip(" ."), with_question=True)

    out = list(answers.values())
    if any(a["field"] in WORK_STATUS_FIELDS for a in out):
        event_type = "work_status_updated"
    elif out:
        event_type = "claim_facts_updated"
    elif control:
        event_type = "caller_control"
    else:
        event_type = "utterance_captured"
    return {"event_type": event_type, "answers": out, "control": control, "clarifications": clarifications}


def rx_quote(text: str, level: str) -> str:
    rx = dict(TREATMENT_LEVELS)[level]
    return rx.search(text).group(0)
