"""Human hand-off: the full brief a Paytm fraud-support agent receives, so the victim never explains twice."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import Approval, Case, Complaint, Deadline
from . import case_service, facts, policy


def escalation_reasons(db: Session, case: Case) -> list[str]:
    """Rule-based triggers. The model never decides these."""
    reasons: list[str] = []
    thr = float(policy.get_policy(db, "approvals")["high_value_threshold_inr"])
    for e in facts.confirmed_evidence(db, case.id):
        if float(e.confirmed_values.get("amount_inr", 0)) >= thr:
            reasons.append(f"high_value (amount at or above {thr:,.0f} INR)")
            break
    if (case.data or {}).get("vulnerable"):
        reasons.append("sensitive_case (victim flagged as vulnerable or distressed)")
    missed = db.execute(select(Deadline).where(Deadline.case_id == case.id, Deadline.status == "MISSED")).scalars().first()
    if missed:
        reasons.append(f"deadline_missed ({missed.kind})")
    return reasons


def build_brief(db: Session, case: Case, reason: str) -> dict:
    ev = facts.confirmed_evidence(db, case.id)
    comps = list(db.execute(select(Complaint).where(Complaint.case_id == case.id)).scalars())
    dls = list(db.execute(select(Deadline).where(Deadline.case_id == case.id)).scalars())
    apps = list(db.execute(select(Approval).where(Approval.case_id == case.id)).scalars())
    msgs = case_service.get_messages(db, case.id)[-8:]
    return {
        "case_id": case.id, "case_type": case.case_type, "state_before_handoff": case.state, "language": case.language,
        "handoff_reason": reason, "automatic_triggers": escalation_reasons(db, case), "generated_at": clock.now_utc().isoformat(),
        "victim": {k: (case.data or {}).get(k) for k in ("victim_name", "victim_mobile", "victim_bank", "victim_upi_id", "vulnerable")},
        "summary": (case.data or {}).get("story_summary"), "scam_type": (case.data or {}).get("scam_type"),
        "authorised_by_victim": (case.data or {}).get("authorised_by_victim"),
        "confirmed_evidence": [e.confirmed_values for e in ev],
        "complaints": [{"channel": c.channel, "status": c.status, "user_reference": c.user_reference} for c in comps],
        "deadlines": [{"kind": d.kind, "due_at_utc": d.due_at.isoformat(), "status": d.status} for d in dls],
        "approvals": [{"action": a.action, "status": a.status, "reason": a.reason} for a in apps],
        "recent_conversation": [{"role": m.role, "text": m.content} for m in msgs],
    }
