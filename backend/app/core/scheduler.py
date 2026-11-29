"""Deadline processing. A pure function does the work; APScheduler just calls it every minute."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import Case, Deadline
from . import case_service, events, handoff, states


def process_due_deadlines(db: Session, now: dt.datetime | None = None) -> list[dict]:
    now = now or clock.now_utc()
    changed: list[dict] = []
    rows = db.execute(select(Deadline).where(Deadline.status == "PENDING", Deadline.due_at <= now)).scalars().all()
    for d in rows:
        case = db.get(Case, d.case_id)
        if case is None or case.state in ("RESOLVED", "ESCALATED"):
            d.status = "DONE"
            continue
        if d.kind == "reversal_due":
            d.status = "MISSED"
            events.append_event(db, case.id, "deadline_missed", {"kind": d.kind, "note": d.note}, actor="system")
            brief = handoff.build_brief(db, case, f"deadline missed: {d.kind}")
            case_service.transition(db, case, "ESCALATED", "system", f"deadline missed: {d.kind}")
            events.append_event(db, case.id, "handoff_created", brief, actor="system")
        else:
            d.status = "DUE"
            events.append_event(db, case.id, "deadline_reached", {"kind": d.kind, "note": d.note}, actor="system")
            case_service.add_message(db, case.id, "system", f"Deadline reached: {d.note}")
        changed.append({"case_id": case.id, "kind": d.kind, "status": d.status})
    db.flush()
    return changed


def _close_out(db: Session, case: Case, actor: str, event_type: str, reason: str) -> None:
    events.append_event(db, case.id, event_type, {}, actor=actor)
    for d in db.execute(select(Deadline).where(Deadline.case_id == case.id, Deadline.status.in_(("PENDING", "DUE")))).scalars():
        d.status = "DONE"
    case_service.transition(db, case, "RESOLVED", actor, reason)  # raises IllegalTransition if not reachable from here


def mark_refund_received(db: Session, case: Case, actor: str = "user") -> None:
    """The user tells us the money came back. We record it and close the case."""
    if case.case_type != "PAYMENT_ISSUE":
        raise states.IllegalTransition("only payment-issue cases can be resolved by a refund")
    _close_out(db, case, actor, "refund_reported_by_user", "user reports the refund arrived")


def mark_case_resolved(db: Session, case: Case, actor: str = "user", note: str | None = None) -> None:
    """The user tells us the matter is settled (money recovered, satisfied with the outcome, etc.)
    and wants the case closed. Works for any case type/state from which RESOLVED is reachable."""
    _close_out(db, case, actor, "case_resolved_by_user", note or "user reports the case is resolved")
