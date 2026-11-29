"""Case lifecycle helpers: every mutation also appends an audit event."""
from __future__ import annotations

import csv
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Case, Message, UpiHandle
from . import events, policy, states

ALLOWED_DETAIL_KEYS = {
    "victim_name", "victim_mobile", "victim_bank", "victim_upi_id", "scam_type",
    "authorised_by_victim", "story_summary", "vulnerable", "issue_scenario", "merchant_name",
}
SCAM_TYPES = {
    "collect_request_approved", "fake_cashback_or_prize", "fake_kyc_or_authority", "remote_access_app",
    "fake_merchant_or_qr", "wrong_or_unknown_transfer", "other",
}


def bootstrap(db: Session, policies_dir: Path, data_dir: Path) -> dict:
    n_pol = policy.load_policies(db, policies_dir)
    n_h = load_handles(db, data_dir / "upi_handles.csv")
    db.commit()
    return {"policies": n_pol, "handles": n_h}


def load_handles(db: Session, csv_path: Path) -> int:
    n = 0
    with csv_path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            h = row["handle"].strip().lower()
            obj = db.get(UpiHandle, h) or UpiHandle(handle=h)
            obj.app, obj.psp_bank, obj.source = row["app"].strip(), (row.get("psp_bank") or "").strip() or None, row.get("source", "").strip()
            db.add(obj)
            n += 1
    db.flush()
    return n


def create_case(db: Session, *, language: str = "en", reporter_id: str = "anonymous", case_type: str = "FRAUD") -> Case:
    states.CaseType(case_type)  # validate
    case = Case(case_type=case_type, language=language if language in ("en", "hi") else "en", reporter_id=reporter_id, data={})
    db.add(case)
    db.flush()
    events.append_event(db, case.id, "case_created", {"case_type": case_type, "language": case.language}, actor="user")
    events.append_event(db, case.id, "state_changed", {"from": None, "to": "REPORTED"}, actor="system")
    return case


def get_case(db: Session, case_id: str) -> Case:
    case = db.get(Case, case_id)
    if case is None:
        raise KeyError(case_id)
    return case


def set_details(db: Session, case: Case, updates: dict, actor: str) -> dict:
    clean = {k: v for k, v in updates.items() if k in ALLOWED_DETAIL_KEYS and v not in (None, "")}
    if clean.get("issue_scenario") not in (None, "debited_not_credited", "debited_no_merchant_confirmation"):
        clean.pop("issue_scenario")
    if "scam_type" in clean and clean["scam_type"] not in SCAM_TYPES:
        clean["scam_type"] = "other"
    if "case_type" in updates and updates["case_type"] in ("FRAUD", "PAYMENT_ISSUE") and case.state == "REPORTED":
        if case.case_type != updates["case_type"]:
            case.case_type = updates["case_type"]
            events.append_event(db, case.id, "case_type_changed", {"case_type": case.case_type}, actor=actor)
    if clean:
        case.data = {**case.data, **clean}
        events.append_event(db, case.id, "details_updated", clean, actor=actor)
    return clean


def transition(db: Session, case: Case, to: str, actor: str, reason: str = "") -> None:
    target = states.check_transition(case.case_type, case.state, to)
    prev = case.state
    case.state = target.value
    events.append_event(db, case.id, "state_changed", {"from": prev, "to": target.value, "reason": reason}, actor=actor)


def add_message(db: Session, case_id: str, role: str, content: str) -> Message:
    m = Message(case_id=case_id, role=role, content=content)
    db.add(m)
    db.flush()
    return m


def get_messages(db: Session, case_id: str) -> list[Message]:
    return list(db.execute(select(Message).where(Message.case_id == case_id).order_by(Message.id)).scalars())


def state_matches_log(db: Session, case: Case) -> bool:
    return events.replay_state(events.list_events(db, case.id)) == case.state
