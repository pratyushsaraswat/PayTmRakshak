import datetime as dt

import pytest

from app.core import case_service, deadlines, events, payment_issue, policy, registry, states, validators
from app.models import CaseEvent


# ---------------- state machine ----------------
def test_fraud_happy_path_allowed():
    path = ["EVIDENCE_VERIFIED", "HOLD_REQUESTED", "COMPLAINTS_PREPARED", "TRACKING", "RESOLVED"]
    cur = "REPORTED"
    for nxt in path:
        states.check_transition("FRAUD", cur, nxt)
        cur = nxt


@pytest.mark.parametrize("cur,nxt", [
    ("REPORTED", "HOLD_REQUESTED"),            # cannot freeze before evidence is verified
    ("REPORTED", "COMPLAINTS_PREPARED"),
    ("EVIDENCE_VERIFIED", "COMPLAINTS_PREPARED"),
    ("HOLD_REQUESTED", "RESOLVED"),
    ("RESOLVED", "TRACKING"),
])
def test_fraud_illegal_jumps_rejected(cur, nxt):
    with pytest.raises(states.IllegalTransition):
        states.check_transition("FRAUD", cur, nxt)


def test_payment_issue_has_its_own_graph():
    states.check_transition("PAYMENT_ISSUE", "EVIDENCE_VERIFIED", "TAT_CHECKED")
    states.check_transition("PAYMENT_ISSUE", "TAT_CHECKED", "WAITING_REFUND")
    with pytest.raises(states.IllegalTransition):
        states.check_transition("PAYMENT_ISSUE", "EVIDENCE_VERIFIED", "HOLD_REQUESTED")
    with pytest.raises(states.IllegalTransition):
        states.check_transition("FRAUD", "EVIDENCE_VERIFIED", "TAT_CHECKED")


def test_human_can_always_take_over_but_not_after_terminal():
    states.check_transition("FRAUD", "REPORTED", "ESCALATED")
    with pytest.raises(states.IllegalTransition):
        states.check_transition("FRAUD", "ESCALATED", "ESCALATED")


# ---------------- event log ----------------
def test_events_are_chained_and_state_replays(db):
    case = case_service.create_case(db)
    case_service.transition(db, case, "EVIDENCE_VERIFIED", "user")
    ok, broken = events.verify_chain(db, case.id)
    assert ok and broken is None
    assert case_service.state_matches_log(db, case)


def test_tampering_is_detected(db):
    case = case_service.create_case(db)
    case_service.set_details(db, case, {"victim_name": "Asha"}, "agent")
    db.commit()
    ev = db.query(CaseEvent).filter_by(case_id=case.id, type="details_updated").one()
    ev.payload = {"victim_name": "Someone Else"}
    db.commit()
    ok, broken = events.verify_chain(db, case.id)
    assert not ok and broken == ev.seq


def test_illegal_transition_through_service_leaves_no_event(db):
    case = case_service.create_case(db)
    before = len(events.list_events(db, case.id))
    with pytest.raises(states.IllegalTransition):
        case_service.transition(db, case, "HOLD_REQUESTED", "agent")
    assert len(events.list_events(db, case.id)) == before and case.state == "REPORTED"


# ---------------- policy ----------------
def test_policies_loaded_with_sources(db):
    tat = policy.get_policy(db, "rbi_tat_upi")
    assert tat["scenarios"]["debited_not_credited"]["tat_days"] == 1
    assert tat["scenarios"]["debited_no_merchant_confirmation"]["tat_days"] == 5
    assert policy.get_policy(db, "rbi_unauthorised_txn")["zero_liability_report_within_working_days"] == 3
    assert policy.get_policy_source(db, "rbi_tat_upi").startswith("https://www.rbi.org.in")


# ---------------- deadlines ----------------
def test_bank_days_exclude_sunday_holiday_and_2nd_4th_saturday():
    assert not deadlines.is_bank_day(dt.date(2026, 11, 29))  # Sunday
    assert not deadlines.is_bank_day(dt.date(2026, 1, 26))   # Republic Day
    assert not deadlines.is_bank_day(dt.date(2026, 11, 14))  # 2nd Saturday
    assert not deadlines.is_bank_day(dt.date(2026, 11, 28))  # 4th Saturday
    assert deadlines.is_bank_day(dt.date(2026, 11, 7))       # 1st Saturday
    assert deadlines.is_bank_day(dt.date(2026, 11, 30))      # Monday


def test_add_working_days_skips_closed_days():
    # Friday 27 Nov 2026 + 1 working day: Sat 28 (4th Sat) and Sun 29 closed -> Mon 30
    assert deadlines.add_days(dt.date(2026, 11, 27), 1, "working") == dt.date(2026, 11, 30)
    assert deadlines.add_days(dt.date(2026, 11, 27), 1, "calendar") == dt.date(2026, 11, 28)
    assert deadlines.add_days(dt.date(2026, 11, 27), 3, "working") == dt.date(2026, 12, 2)


def test_days_late_counts_only_in_chosen_mode():
    due = dt.date(2026, 11, 30)  # Monday
    assert deadlines.days_between(due, dt.date(2026, 11, 30)) == 0
    assert deadlines.days_between(due, dt.date(2026, 12, 3), "working") == 3
    assert deadlines.days_between(due, dt.date(2026, 12, 3), "calendar") == 3


# ---------------- validators ----------------
def test_validators(db):
    good = {"amount_inr": 1200, "utr": "412345678901", "payee_vpa": "shop@okaxis", "timestamp_iso": "2026-11-29T10:12:00"}
    assert validators.validate_values(db, good).ok
    bad = dict(good, utr="12345", payee_vpa="no-handle", amount_inr=-5)
    fields = {i.field for i in validators.validate_values(db, bad).blocking}
    assert fields == {"utr", "payee_vpa", "amount_inr"}
    unknown = validators.validate_values(db, dict(good, payee_vpa="x@weirdbank"))
    assert unknown.ok and unknown.issues[0].problem == "unknown_handle"  # warned, not blocked
    assert {i.field for i in validators.validate_values(db, {}).blocking} == set(validators.REQUIRED_FIELDS)


def test_low_confidence_flagged():
    issues = validators.confidence_issues({"utr": 0.5, "amount_inr": 0.99}, 0.85)
    assert [i.field for i in issues] == ["utr"]


# ---------------- payment issue ----------------
def _txn(i, utr, minutes, status, amount=1200.0, vpa="shop@okaxis"):
    return payment_issue.Txn(i, utr, vpa, amount, dt.datetime(2026, 11, 26, 10, 0) + dt.timedelta(minutes=minutes), status)


def test_duplicate_detected_and_disputed_is_the_failed_one():
    groups = payment_issue.find_duplicates([_txn("a", "111111111111", 0, "success"), _txn("b", "222222222222", 1, "failed")], 15)
    assert len(groups) == 1 and groups[0].disputed.utr == "222222222222" and groups[0].kept.utr == "111111111111"


def test_not_duplicate_when_different_amount_payee_or_far_apart():
    base = _txn("a", "111111111111", 0, "success")
    assert not payment_issue.find_duplicates([base, _txn("b", "222222222222", 1, "failed", amount=1300)], 15)
    assert not payment_issue.find_duplicates([base, _txn("b", "222222222222", 1, "failed", vpa="other@ybl")], 15)
    assert not payment_issue.find_duplicates([base, _txn("b", "222222222222", 90, "failed")], 15)
    assert not payment_issue.find_duplicates([base, _txn("b", "111111111111", 1, "failed")], 15)  # same UTR = same txn


def test_tat_and_compensation_from_policy(db):
    tat = policy.get_policy(db, "rbi_tat_upi")
    t = dt.datetime(2026, 11, 26, 10, 0)  # Thursday; T+1 working day = Friday 27 Nov
    inside = payment_issue.evaluate_tat(tat, "debited_not_credited", t, dt.date(2026, 11, 27))
    assert inside.within_window and inside.compensation_inr == 0 and inside.due_on == dt.date(2026, 11, 27)
    late = payment_issue.evaluate_tat(tat, "debited_not_credited", t, dt.date(2026, 12, 2))
    # working days after Fri 27 Nov: Sat 28 closed, Sun 29 closed, Mon 30, Tue 1, Wed 2 -> 3 days late
    assert late.days_late == 3 and late.compensation_inr == 300.0 and not late.within_window
    merchant = payment_issue.evaluate_tat(tat, "debited_no_merchant_confirmation", t, dt.date(2026, 12, 2))
    # Fri 27 (1), Sat 28 closed, Sun 29 closed, Mon 30 (2), Tue 1 (3), Wed 2 (4), Thu 3 (5)
    assert merchant.tat_days == 5 and merchant.due_on == dt.date(2026, 12, 3) and merchant.within_window


# ---------------- registry ----------------
def _report(db, n, vpa="scam@ybl", amount=500.0):
    case = case_service.create_case(db, reporter_id=f"user-{n}")
    return registry.add_report(db, vpa=vpa, case_id=case.id, reporter_id=f"user-{n}", utr=f"{n:012d}", amount_inr=amount, scam_type="other")


def test_registry_needs_several_distinct_reporters(db):
    assert _report(db, 1).status == "none"
    assert _report(db, 2).status == "none"
    rep = _report(db, 3)
    assert rep.status == "reported" and rep.distinct_reporters == 3 and rep.total_amount_inr == 1500.0


def test_one_reporter_cannot_inflate_count(db):
    case = case_service.create_case(db, reporter_id="same")
    for i in range(5):
        registry.add_report(db, vpa="scam@ybl", case_id=case.id, reporter_id="same", utr=f"{i:012d}", amount_inr=100, scam_type=None)
    assert registry.recompute(db, "scam@ybl").distinct_reporters == 1


def test_confirmed_only_by_named_human_and_survives_recount(db):
    for n in (1, 2, 3):
        _report(db, n)
    with pytest.raises(ValueError):
        registry.review(db, "scam@ybl", "  ", "confirmed")
    registry.review(db, "scam@ybl", "reviewer-priya", "confirmed", "matched bank freeze")
    _report(db, 4)
    view = registry.public_view(db, "scam@ybl")
    assert view["status"] == "confirmed" and view["reviewed_by"] == "reviewer-priya"
    assert "convict" not in str(view).lower()


def test_old_reports_decay(db):
    from app import clock
    for n in (1, 2, 3):
        _report(db, n)
    assert registry.public_view(db, "scam@ybl")["status"] == "reported"
    clock.advance(days=91)
    assert registry.public_view(db, "scam@ybl")["status"] == "none"


def test_public_view_hides_reporters(db):
    for n in (1, 2, 3):
        _report(db, n)
    view = registry.public_view(db, "scam@ybl")
    assert "user-1" not in str(view) and view["label"] == "Reported by 3 users (verified evidence)"
