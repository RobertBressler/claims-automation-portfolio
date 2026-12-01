"""The bounded interview: a fixed list of questions and every line the system can say.

Work-status screening questions come first so that a concern is found early.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Question:
    id: str
    prompt: str
    expects: str                  # yes_no | answer
    primary_field: str | None
    confirm: bool = False         # read the answer back before moving on
    work_status: bool = False


QUESTIONS: list[Question] = [
    Question("consent",
             "Hello. This is a synthetic demonstration of an automated work injury intake interview. "
             "Please do not share real personal or medical information. "
             "You can ask for a person, or say stop, at any time. If this is an emergency, call 911. "
             "Would you like to continue with the automated questions?", "yes_no", None),
    Question("missed_work",
             "Since the injury, have you missed any scheduled work time? That includes leaving early, "
             "or days covered by paid time off or sick leave.", "yes_no", "missed_work", confirm=True, work_status=True),
    Question("reduced_hours", "Are you working fewer hours, or earning less, than before the injury?",
             "yes_no", "reduced_hours", work_status=True),
    Question("restrictions", "Has a doctor or your employer given you any work restrictions, such as light duty or no lifting?",
             "yes_no", "restrictions", confirm=True, work_status=True),
    Question("employer_name", "What is the name of your employer?", "answer", "employer_name", confirm=True),
    Question("date_of_injury", "What was the date of the injury? Please include the year.", "answer",
             "date_of_injury", confirm=True),
    Question("incident_description", "In a sentence or two, what happened?", "answer", "incident_description"),
    Question("body_part", "Which part of your body was injured?", "answer", "body_part"),
    Question("treatment", "Have you received any medical treatment for this injury? If so, where?", "answer",
             "treatment_received"),
    Question("outstanding", "Is there anything you were unsure about, or anything else a person should know?",
             "answer", "outstanding_information"),
]
BY_ID = {q.id: q for q in QUESTIONS}
WORK_STATUS_FIELDS = {"missed_work", "able_to_work", "paid_leave_used", "reduced_hours", "restrictions",
                      "restrictions_detail", "modified_duty_available"}

CAPACITY_CLARIFY = ("I want to be sure I heard that correctly. Are you able to work right now? "
                    "Please answer yes, I can work, or no, I cannot work.")
CLOSING = ("Thank you. Your answers have been recorded and will be reviewed by a person. "
           "No decision about this report has been made. This demonstration is now finished.")
HANDOFF_REQUESTED = ("I'm pausing the automated questions so a person can help with this. "
                     "I have asked for a staff member to join by text chat. Please stay on this page.")
HANDOFF_WAITING = "The automated questions are paused while we wait for a staff member. Please stay on this page."
HANDOFF_UNAVAILABLE = ("No staff member has joined, so I cannot connect you right now. Your answers so far and the reason "
                       "for the handoff are saved as an open task for a person to pick up. Nothing has been scheduled. "
                       "The automated questions will stay paused.")
STOPPED = ("Okay, I have stopped the interview. What you told me so far is saved for a person to review. "
           "Nothing else will be asked.")
SPEECH_FAILURE = ("I could not process that audio, so nothing was recorded as an answer. "
                  "You can try again, type your answer, or ask for a person.")
SILENCE = ["I didn't hear anything. ", "I still didn't hear anything. Are you there? "]
UNCLEAR = "Sorry, I didn't catch that clearly. "
NOT_UNDERSTOOD = "Sorry, I didn't understand that as an answer. "
ENDED = "This interview has ended. A person will review what was collected."


def next_question(after: str) -> Question | None:
    ids = [q.id for q in QUESTIONS]
    i = ids.index(after) + 1
    return QUESTIONS[i] if i < len(QUESTIONS) else None


def say_date(value: dict) -> str:
    if value.get("precision") == "day" and value.get("value"):
        d = date.fromisoformat(value["value"])
        return f"{d.strftime('%B')} {d.day}, {d.year}"
    return f"{value.get('raw')} - with no exact date I can record"


def readback(field: str, state: str, value) -> str:
    """Words used to confirm an important answer."""
    if state == "unknown":
        return {"missed_work": "you are not sure whether you have missed any scheduled work time",
                "restrictions": "you are not sure whether you have any work restrictions",
                "employer_name": "you are not sure of your employer's name",
                "date_of_injury": "you are not sure of the date of the injury"}[field]
    if field == "missed_work":
        return "you have missed scheduled work time" if value else "you have not missed any scheduled work time"
    if field == "restrictions":
        return "you have been given work restrictions" if value else "you have no work restrictions"
    if field == "employer_name":
        return f"your employer is {value}"
    if field == "date_of_injury":
        return f"the injury happened on {say_date(value)}"
    return str(value)
