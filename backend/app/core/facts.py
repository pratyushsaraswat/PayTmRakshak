"""ComplaintFacts: the single immutable record every complaint is generated from.

It is built only from *user-confirmed* evidence and details. If something is missing, generation is blocked and
the agent must ask the user; nothing is ever filled in by the model.
"""
from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import Case, Evidence
from . import payment_issue, policy, validators


class MissingFacts(Exception):
    def __init__(self, fields: list[str]):
        self.fields = fields
        super().__init__("missing: " + ", ".join(fields))


class ComplaintFacts(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    case_type: str
    victim_name: str
    victim_mobile: str
    victim_bank: str | None = None
    victim_upi_id: str | None = None
    amount_inr: float
    utr: str
    payee_vpa: str
    payee_bank: str | None = None
    txn_time: dt.datetime
    scam_type: str | None = None
    authorised_by_victim: bool | None = None
    story_summary: str
    # payment-issue only
    other_utr: str | None = None
    scenario: str | None = None
    scenario_label: str | None = None
    due_on: dt.date | None = None
    days_late: int = 0
    compensation_inr: float = 0.0
    per_day_inr: float = 0.0


def confirmed_evidence(db: Session, case_id: str) -> list[Evidence]:
    rows = db.execute(select(Evidence).where(Evidence.case_id == case_id, Evidence.confirmed.is_(True)).order_by(Evidence.created_at, Evidence.id)).scalars()
    return list(rows)


def _txns(rows: list[Evidence]) -> list[payment_issue.Txn]:
    out = []
    for e in rows:
        v = e.confirmed_values
        out.append(payment_issue.Txn(
            evidence_id=e.id, utr=v["utr"], payee_vpa=v["payee_vpa"], amount_inr=float(v["amount_inr"]),
            time=validators.parse_timestamp(v["timestamp_iso"]), status=v.get("status", "unknown"),
        ))
    return out


def build_facts(db: Session, case: Case, as_of: dt.date | None = None) -> ComplaintFacts:
    d = case.data or {}
    missing: list[str] = []
    rows = confirmed_evidence(db, case.id)
    if not rows:
        missing.append("confirmed payment evidence")
    for key in ("victim_name", "victim_mobile", "story_summary"):
        if not d.get(key):
            missing.append(key)
    if case.case_type == "FRAUD":
        if not d.get("scam_type"):
            missing.append("scam_type")
        if d.get("authorised_by_victim") is None:
            missing.append("authorised_by_victim (did the victim approve/enter their PIN, or not?)")
    if missing:
        raise MissingFacts(missing)

    txns = _txns(rows)
    other_utr = None
    tat_kwargs: dict = {}
    if case.case_type == "PAYMENT_ISSUE":
        window = int(policy.get_policy(db, "approvals")["duplicate_window_minutes"])
        groups = payment_issue.find_duplicates(txns, window)
        disputed = groups[0].disputed if groups else txns[0]
        other_utr = groups[0].kept.utr if groups else None
        scenario = d.get("issue_scenario") or "debited_not_credited"
        tat_policy = policy.get_policy(db, "rbi_tat_upi")
        tat = payment_issue.evaluate_tat(tat_policy, scenario, disputed.time, as_of or clock.today_ist())
        tat_kwargs = dict(
            other_utr=other_utr, scenario=scenario, scenario_label=tat.label, due_on=tat.due_on, days_late=tat.days_late,
            compensation_inr=tat.compensation_inr,
            per_day_inr=float(tat_policy["scenarios"][scenario]["compensation_per_day_inr"]),
        )
    else:
        disputed = txns[0]

    handle = validators.lookup_handle(db, disputed.payee_vpa)
    payee_bank = None
    if handle:
        payee_bank = f"{handle.app}" + (f" / {handle.psp_bank}" if handle.psp_bank else "")
    return ComplaintFacts(
        case_id=case.id, case_type=case.case_type, victim_name=d["victim_name"], victim_mobile=d["victim_mobile"],
        victim_bank=d.get("victim_bank"), victim_upi_id=d.get("victim_upi_id"), amount_inr=disputed.amount_inr,
        utr=disputed.utr, payee_vpa=disputed.payee_vpa, payee_bank=payee_bank, txn_time=disputed.time,
        scam_type=d.get("scam_type"), authorised_by_victim=d.get("authorised_by_victim"), story_summary=d["story_summary"],
        **tat_kwargs,
    )
