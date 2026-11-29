"""Agent tools behind a guard.

The model chooses tools; this module decides whether each call is allowed, using the case state machine and the
policy table. A refused call is logged (`tool_blocked`) and the model is told why, so it can adapt.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..logging_conf import get_logger
from ..models import Approval, Case, Deadline
from ..ports import Services
from . import case_service, complaints, deadlines, events, facts, handoff, payment_issue, policy

log = get_logger("tools")

TERMINAL = {"RESOLVED", "ESCALATED"}


@dataclass
class ToolContext:
    db: Session
    case: Case
    services: Services
    actor: str = "agent"


TOOL_SCHEMAS = [
    {
        "name": "set_case_details",
        "description": "Save facts the user has told you. Only save what the user actually said; never guess. Use case_type PAYMENT_ISSUE for stuck/failed/double-debit payments and FRAUD for cheating or scams.",
        "input_schema": {
            "type": "object",
            "properties": {
                "case_type": {"type": "string", "enum": ["FRAUD", "PAYMENT_ISSUE"]},
                "victim_name": {"type": "string"}, "victim_mobile": {"type": "string"},
                "victim_bank": {"type": "string", "description": "bank or UPI app the money left from"},
                "victim_upi_id": {"type": "string"}, "merchant_name": {"type": "string"},
                "scam_type": {"type": "string", "enum": sorted(case_service.SCAM_TYPES)},
                "authorised_by_victim": {"type": "boolean", "description": "true if the user approved the payment, entered their PIN or scanned a QR; false if money left without their action"},
                "story_summary": {"type": "string", "description": "2-4 sentences in the user's own account, in English, no invented details"},
                "vulnerable": {"type": "boolean", "description": "true if the user seems elderly, very distressed or at risk"},
                "issue_scenario": {"type": "string", "enum": ["debited_not_credited", "debited_no_merchant_confirmation"]},
            },
        },
    },
    {"name": "get_case_status", "description": "See the case state, what is still missing and what the user must do next.", "input_schema": {"type": "object", "properties": {}}},
    {
        "name": "request_hold",
        "description": "FRAUD only. Ask for a hold on the receiving account. Needs user-confirmed evidence. In this prototype it is recorded in a sandbox and does not freeze anything.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "check_payment_issue",
        "description": "PAYMENT_ISSUE only. Detect a duplicate debit and check the RBI refund deadline for the confirmed screenshots.",
        "input_schema": {"type": "object", "properties": {"scenario": {"type": "string", "enum": ["debited_not_credited", "debited_no_merchant_confirmation"]}}},
    },
    {
        "name": "prepare_complaints",
        "description": "Generate the complaint documents from confirmed facts. Fails and lists missing fields if something is not yet known. For payment issues it is refused while the bank is still inside its refund window.",
        "input_schema": {"type": "object", "properties": {"user_insists": {"type": "boolean", "description": "true only if the user explicitly insists on complaining before the deadline"}}},
    },
    {
        "name": "escalate_to_human",
        "description": "Hand the whole case to a Paytm support person. Use when the user asks for a person, is distressed, or the case is beyond you.",
        "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]},
    },
]

RULES = {
    "set_case_details": {},
    "get_case_status": {"log": False, "allow_terminal": True},
    "request_hold": {"case_types": {"FRAUD"}, "states": {"EVIDENCE_VERIFIED"}},
    "check_payment_issue": {"case_types": {"PAYMENT_ISSUE"}, "states": {"EVIDENCE_VERIFIED", "TAT_CHECKED", "WAITING_REFUND"}},
    "prepare_complaints": {"states": {"HOLD_REQUESTED", "TAT_CHECKED", "WAITING_REFUND"}},
    "escalate_to_human": {},
}

HINTS = {
    ("request_hold", "REPORTED"): "Evidence is not verified yet. Ask the user to upload the payment screenshot and confirm the values. Only the user can confirm them.",
    ("prepare_complaints", "REPORTED"): "Evidence is not verified yet. Ask the user to upload and confirm the payment screenshot first.",
    ("prepare_complaints", "EVIDENCE_VERIFIED"): "For fraud, request the hold first. For a payment issue, run check_payment_issue first.",
    ("check_payment_issue", "REPORTED"): "Evidence is not verified yet. Ask the user to upload and confirm the screenshot(s).",
}


def missing_details(db: Session, case: Case) -> list[str]:
    d, miss = case.data or {}, []
    for k in ("victim_name", "victim_mobile", "story_summary"):
        if not d.get(k):
            miss.append(k)
    if case.case_type == "FRAUD":
        if not d.get("scam_type"):
            miss.append("scam_type")
        if d.get("authorised_by_victim") is None:
            miss.append("authorised_by_victim")
    if not facts.confirmed_evidence(db, case.id):
        miss.append("confirmed_payment_evidence (user must upload and confirm a screenshot in the app)")
    return miss


def _next_for_user(db: Session, case: Case) -> list[str]:
    if case.state == "REPORTED":
        return ["Upload the payment screenshot and confirm the values shown."]
    if case.state == "COMPLAINTS_PREPARED":
        return ["Review and approve each complaint, then file it and enter the reference number you receive."]
    return []


# ---------------------------------------------------------------- guard + dispatch
def execute(ctx: ToolContext, name: str, args: dict | None) -> dict:
    args = args or {}
    rule = RULES.get(name)
    if rule is None:
        return {"ok": False, "error": f"unknown tool {name}"}
    case = ctx.case
    reason = None
    if case.state in TERMINAL and not rule.get("allow_terminal"):
        reason = f"case is {case.state}; no further actions"
    elif "case_types" in rule and case.case_type not in rule["case_types"]:
        reason = f"{name} is not available for {case.case_type} cases"
    elif "states" in rule and case.state not in rule["states"]:
        reason = f"{name} is not allowed while the case is {case.state}"
    if reason:
        log.warning("case=%s tool BLOCKED: %s(%s) in state=%s reason=%r", case.id, name, args, case.state, reason)
        events.append_event(ctx.db, case.id, "tool_blocked", {"tool": name, "args": args, "reason": reason, "state": case.state}, actor=ctx.actor)
        return {"ok": False, "blocked": True, "reason": reason, "state": case.state, "hint": HINTS.get((name, case.state), "")}
    result = HANDLERS[name](ctx, args)
    result.setdefault("state", case.state)
    log.info("case=%s tool allowed: %s(%s) -> ok=%s", case.id, name, args, result.get("ok"))
    if rule.get("log", True):
        events.append_event(ctx.db, case.id, "tool_call", {"tool": name, "args": args, "ok": result.get("ok"), "result_keys": sorted(result)}, actor=ctx.actor)
    return result


# ---------------------------------------------------------------- handlers
def _set_details(ctx: ToolContext, args: dict) -> dict:
    saved = case_service.set_details(ctx.db, ctx.case, args, ctx.actor)
    return {"ok": True, "saved": sorted(saved), "still_missing": missing_details(ctx.db, ctx.case), "case_type": ctx.case.case_type}


def _status(ctx: ToolContext, args: dict) -> dict:
    return {
        "ok": True, "case_type": ctx.case.case_type, "still_missing": missing_details(ctx.db, ctx.case),
        "user_must_do": _next_for_user(ctx.db, ctx.case), "automatic_escalation_triggers": handoff.escalation_reasons(ctx.db, ctx.case),
        "pending_approvals": [a.action for a in ctx.db.execute(select(Approval).where(Approval.case_id == ctx.case.id, Approval.status == "PENDING")).scalars()],
    }


def perform_hold(db: Session, case: Case, services: Services, actor: str) -> dict:
    primary = facts.confirmed_evidence(db, case.id)[0].confirmed_values
    receipt = services.fraudnet.request_hold(case_id=case.id, utr=primary["utr"], payee_vpa=primary["payee_vpa"], amount_inr=float(primary["amount_inr"]))
    events.append_event(db, case.id, "hold_requested", {
        "reference": receipt.reference, "simulated": receipt.simulated, "message": receipt.message,
        "utr": primary["utr"], "payee_vpa": primary["payee_vpa"],
    }, actor=actor)
    case_service.transition(db, case, "HOLD_REQUESTED", actor, "hold requested")
    return {"ok": True, "status": "hold_recorded", "simulated": receipt.simulated, "reference": receipt.reference, "message": receipt.message}


def _request_hold(ctx: ToolContext, args: dict) -> dict:
    db, case = ctx.db, ctx.case
    amount = float(facts.confirmed_evidence(db, case.id)[0].confirmed_values["amount_inr"])
    thr = float(policy.get_policy(db, "approvals")["high_value_threshold_inr"])
    prior = list(db.execute(select(Approval).where(Approval.case_id == case.id, Approval.action == "request_hold")).scalars())
    if any(a.status == "APPROVED" for a in prior) or amount < thr:
        return perform_hold(db, case, ctx.services, ctx.actor)
    if any(a.status == "PENDING" for a in prior):
        return {"ok": True, "status": "awaiting_human_approval", "message": "A Paytm reviewer has not yet approved this hold."}
    if any(a.status == "REJECTED" for a in prior):
        return {"ok": False, "status": "rejected_by_reviewer", "message": "A reviewer declined the hold. Do not retry; offer a human hand-off."}
    ap = Approval(case_id=case.id, action="request_hold", args={"amount_inr": amount}, reason=f"amount {amount:,.0f} is at or above the {thr:,.0f} INR approval threshold")
    db.add(ap)
    db.flush()
    events.append_event(db, case.id, "approval_requested", {"approval_id": ap.id, "action": "request_hold", "reason": ap.reason}, actor=ctx.actor)
    return {"ok": True, "status": "awaiting_human_approval", "approval_id": ap.id, "reason": ap.reason}


def decide_approval(db: Session, case: Case, ap: Approval, approve: bool, approver: str, services: Services) -> dict:
    if ap.case_id != case.id or ap.status != "PENDING":
        raise ValueError("approval is not pending for this case")
    if not approver.strip():
        raise ValueError("a named approver is required")
    ap.status, ap.approver, ap.decided_at = ("APPROVED" if approve else "REJECTED"), approver, clock.now_utc()
    events.append_event(db, case.id, "approval_decided", {"approval_id": ap.id, "action": ap.action, "approved": approve}, actor=approver)
    if approve and ap.action == "request_hold" and case.state == "EVIDENCE_VERIFIED":
        return perform_hold(db, case, services, approver)
    return {"ok": True, "approved": approve}


def analyse_payment_issue(db: Session, case: Case, scenario: str | None = None) -> dict:
    rows = facts.confirmed_evidence(db, case.id)
    txns = facts._txns(rows)
    window = int(policy.get_policy(db, "approvals")["duplicate_window_minutes"])
    groups = payment_issue.find_duplicates(txns, window)
    scenario = scenario or (case.data or {}).get("issue_scenario") or "debited_not_credited"
    disputed = groups[0].disputed if groups else txns[0]
    tat = payment_issue.evaluate_tat(policy.get_policy(db, "rbi_tat_upi"), scenario, disputed.time, clock.today_ist())
    return {"txns": txns, "groups": groups, "disputed": disputed, "tat": tat, "scenario": scenario}


def _add_deadline(db: Session, case: Case, kind: str, due_at: dt.datetime, note: str, source: str | None = None) -> None:
    existing = db.execute(select(Deadline).where(Deadline.case_id == case.id, Deadline.kind == kind)).scalars().first()
    if existing:
        if existing.status == "PENDING" and existing.due_at != due_at:
            existing.due_at, existing.note = due_at, note
            db.flush()
        return
    db.add(Deadline(case_id=case.id, kind=kind, due_at=due_at, note=note, source_url=source))
    db.flush()
    events.append_event(db, case.id, "deadline_created", {"kind": kind, "due_at_utc": due_at.isoformat(), "note": note}, actor="system")


def _check_payment_issue(ctx: ToolContext, args: dict) -> dict:
    db, case = ctx.db, ctx.case
    if not facts.confirmed_evidence(db, case.id):
        return {"ok": False, "error": "no confirmed evidence yet; ask the user to upload and confirm the screenshot(s)"}
    if args.get("scenario") not in (None, "debited_not_credited", "debited_no_merchant_confirmation"):
        return {"ok": False, "error": "unknown scenario", "hint": "Use debited_not_credited or debited_no_merchant_confirmation."}
    if args.get("scenario"):
        case_service.set_details(db, case, {"issue_scenario": args["scenario"]}, ctx.actor)
    a = analyse_payment_issue(db, case, args.get("scenario"))
    tat, disputed, groups = a["tat"], a["disputed"], a["groups"]
    if case.state == "EVIDENCE_VERIFIED":
        case_service.transition(db, case, "TAT_CHECKED", ctx.actor, "RBI turnaround window evaluated")
    if tat.within_window and case.state == "TAT_CHECKED":
        case_service.transition(db, case, "WAITING_REFUND", ctx.actor, "inside RBI refund window")
    if tat.within_window:
        _add_deadline(db, case, "refund_due", deadlines.end_of_day_utc(tat.due_on), f"Refund due by {tat.due_on:%d %b %Y} ({tat.label})", policy.get_policy_source(db, "rbi_tat_upi"))
    out = {
        "ok": True, "duplicate_debit_found": bool(groups), "disputed_utr": disputed.utr,
        "other_utr": groups[0].kept.utr if groups else None, "amount_inr": disputed.amount_inr,
        "scenario": tat.label, "refund_due_on": tat.due_on.isoformat(), "within_window": tat.within_window,
        "days_late": tat.days_late, "compensation_inr": tat.compensation_inr, "day_counting": tat.day_counting,
    }
    if tat.within_window:
        out["advice"] = (f"The bank still has until {tat.due_on:%d %b %Y} to reverse this automatically. Tell the user to wait, "
                         "NOT to pay again (retrying can create another debit), and that Rakshak will check at the deadline.")
    else:
        out["advice"] = (f"The deadline passed on {tat.due_on:%d %b %Y}. The reversal is {tat.days_late} day(s) late, so compensation of "
                         f"{tat.compensation_inr:,.0f} INR can be claimed. Call prepare_complaints once you have the user's name, mobile and account.")
    if groups and all(t.status == "success" for t in groups[0].txns):
        out["note"] = "Both debits show success. Ask whether the shop received both payments."
    return out


def _prepare_complaints(ctx: ToolContext, args: dict) -> dict:
    db, case = ctx.db, ctx.case
    if case.case_type == "PAYMENT_ISSUE" and facts.confirmed_evidence(db, case.id):
        tat = analyse_payment_issue(db, case)["tat"]
        if tat.within_window and not args.get("user_insists"):
            events.append_event(db, case.id, "tool_blocked", {"tool": "prepare_complaints", "reason": "bank_still_has_time", "due_on": tat.due_on.isoformat()}, actor=ctx.actor)
            return {"ok": False, "blocked": True, "reason": "bank_still_has_time", "due_on": tat.due_on.isoformat(),
                    "hint": "Tell the user the bank has until the due date. Rakshak will prepare the complaint then, unless they insist now."}
    try:
        pack = complaints.generate_pack(db, case, ctx.services.narrator)
    except facts.MissingFacts as miss:
        return {"ok": False, "error": "missing_facts", "fields": miss.fields, "hint": "Ask the user for these (one or two at a time), save them with set_case_details."}
    case_service.transition(db, case, "COMPLAINTS_PREPARED", ctx.actor, "complaint pack generated")
    ist_today = clock.today_ist()
    _add_deadline(db, case, "bank_ack_followup", clock.now_utc() + dt.timedelta(hours=int(policy.get_policy(db, "fraud_process")["bank_ack_followup_hours"])),
                  "Check that the bank/app has acknowledged your complaint and given you a complaint number")
    if case.case_type == "FRAUD" and (case.data or {}).get("authorised_by_victim") is False:
        days = int(policy.get_policy(db, "rbi_unauthorised_txn")["shadow_reversal_within_working_days"])
        _add_deadline(db, case, "reversal_due", deadlines.end_of_day_utc(deadlines.add_days(ist_today, days, "working")),
                      f"Bank should credit an unauthorised debit within {days} working days of notification", policy.get_policy_source(db, "rbi_unauthorised_txn"))
    steps = (["Call 1930 now and read the prepared script; enter the acknowledgement number in the case.",
              "Review and approve the bank complaint, file it, and enter its complaint number."]
             if case.case_type == "FRAUD" else ["Raise the prepared ticket in the Paytm app and enter the complaint number in the case."])
    return {"ok": True, "prepared": [c.channel for c in pack.complaints], "narrative_source": pack.narrative_source, "next_steps_for_user": steps,
            "note": "Documents are PREPARED only. The user reviews, approves and files them; nothing has been sent to any authority."}


def _escalate(ctx: ToolContext, args: dict) -> dict:
    db, case = ctx.db, ctx.case
    brief = handoff.build_brief(db, case, args.get("reason") or "requested")
    case_service.transition(db, case, "ESCALATED", ctx.actor, args.get("reason") or "handed to a human")
    events.append_event(db, case.id, "handoff_created", brief, actor=ctx.actor)
    return {"ok": True, "handoff": True, "message": "A Paytm support person now has the full case brief."}


HANDLERS = {
    "set_case_details": _set_details, "get_case_status": _status, "request_hold": _request_hold,
    "check_payment_issue": _check_payment_issue, "prepare_complaints": _prepare_complaints, "escalate_to_human": _escalate,
}
