"""Case state machines. Illegal jumps raise; the LLM can never skip a step."""
from __future__ import annotations

from enum import Enum


class CaseType(str, Enum):
    FRAUD = "FRAUD"
    PAYMENT_ISSUE = "PAYMENT_ISSUE"


class State(str, Enum):
    REPORTED = "REPORTED"
    EVIDENCE_VERIFIED = "EVIDENCE_VERIFIED"
    HOLD_REQUESTED = "HOLD_REQUESTED"          # fraud only (sandbox in the prototype)
    TAT_CHECKED = "TAT_CHECKED"                # payment issue only
    WAITING_REFUND = "WAITING_REFUND"          # payment issue only: inside the RBI window
    COMPLAINTS_PREPARED = "COMPLAINTS_PREPARED"
    TRACKING = "TRACKING"                      # user has filed and recorded a reference
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"                    # handed to a human


TERMINAL = {State.RESOLVED, State.ESCALATED}

_FRAUD = {
    State.REPORTED: {State.EVIDENCE_VERIFIED},
    State.EVIDENCE_VERIFIED: {State.HOLD_REQUESTED},
    State.HOLD_REQUESTED: {State.COMPLAINTS_PREPARED},
    State.COMPLAINTS_PREPARED: {State.TRACKING},
    State.TRACKING: {State.RESOLVED},
}

_PAYMENT = {
    State.REPORTED: {State.EVIDENCE_VERIFIED},
    State.EVIDENCE_VERIFIED: {State.TAT_CHECKED},
    State.TAT_CHECKED: {State.WAITING_REFUND, State.COMPLAINTS_PREPARED, State.RESOLVED},
    State.WAITING_REFUND: {State.COMPLAINTS_PREPARED, State.RESOLVED},
    State.COMPLAINTS_PREPARED: {State.TRACKING, State.RESOLVED},
    State.TRACKING: {State.RESOLVED},
}

GRAPHS = {CaseType.FRAUD: _FRAUD, CaseType.PAYMENT_ISSUE: _PAYMENT}


class IllegalTransition(ValueError):
    pass


def allowed_next(case_type: CaseType | str, current: State | str) -> set[State]:
    ct, cur = CaseType(case_type), State(current)
    nxt = set(GRAPHS[ct].get(cur, set()))
    if cur not in TERMINAL:
        nxt.add(State.ESCALATED)  # a human can always take over
    if cur is State.ESCALATED:
        nxt.add(State.RESOLVED)  # the reviewer who took the case over can close it out
    return nxt


def check_transition(case_type: CaseType | str, current: State | str, target: State | str) -> State:
    target = State(target)
    if target not in allowed_next(case_type, current):
        raise IllegalTransition(f"{case_type}: {State(current).value} -> {target.value} is not allowed")
    return target
