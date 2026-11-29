"""Test matrix for the "payment stuck / charged twice" feature (PAYMENT_ISSUE cases).

Groups:
  A. duplicate detection (pure logic)
  B. RBI turnaround time, bank-day calendar and compensation (pure logic, fixed dates)
  C. agent tools and guard (database, with "today" frozen)
  D. case lifecycle: refund received, deadlines, audit chain
  E. HTTP API

Tests marked xfail(strict=True) document behaviour we believe is wrong today. They keep the suite green, and they
start failing (on purpose) as soon as someone fixes the bug, so the marker can be removed.
"""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.adapters.sandbox import SandboxFraudNet
from app.api import create_app
from app.core import case_service, events, evidence_service, facts, payment_issue, policy, scheduler, states, tools
from app.db import create_all, make_engine, make_session_factory
from app.models import Complaint, Deadline
from app.ports import Services

from .fakes import FakeNarrator, ScriptedLLM

D = dt.date
T = dt.datetime
STORY = "I paid a shop; the app froze; I paid again and was debited twice."


# ---------------------------------------------------------------------------------------------- helpers
def txn(i, minutes, status="success", *, amount=1200.0, vpa="medico@okaxis", utr=None, base=T(2026, 11, 26, 10, 0)):
    return payment_issue.Txn(str(i), utr or f"5{i:011d}", vpa, amount, base + dt.timedelta(minutes=minutes), status)


def freeze_today(monkeypatch, day: D) -> None:
    """tools.py / facts.py call clock.today_ist() for 'as of'. Freeze it so date maths is deterministic."""
    monkeypatch.setattr(clock, "today_ist", lambda: day)


def new_payment_case(db, *, language="en", **detail_over):
    case = case_service.create_case(db, case_type="PAYMENT_ISSUE", language=language, reporter_id="pi-user")
    det = {"victim_name": "Ravi Kumar", "victim_mobile": "9811111111", "victim_bank": "HDFC Bank", "story_summary": STORY}
    det.update(detail_over)
    case_service.set_details(db, case, {k: v for k, v in det.items() if v is not None}, "agent")
    return case


def add_ev(db, case, ts: str, status="success", *, utr="511111111111", amount=1200, vpa="medico@okaxis"):
    return evidence_service.create_manual(db, case, {"amount_inr": amount, "utr": utr, "payee_vpa": vpa, "timestamp_iso": ts, "status": status})


def double_debit(db, day="2026-11-26", first="10:00", second="10:01", statuses=("success", "failed"), **kw):
    case = new_payment_case(db, **kw)
    add_ev(db, case, f"{day}T{first}:00", statuses[0], utr="511111111111")
    add_ev(db, case, f"{day}T{second}:00", statuses[1], utr="522222222222")
    return case


def ctx(db, case, narrator=None):
    return tools.ToolContext(db=db, case=case, services=Services(fraudnet=SandboxFraudNet(), narrator=narrator))


def run(db, case, name, **args):
    return tools.execute(ctx(db, case), name, args)


def ticket_text(db, case):
    return db.query(Complaint).filter_by(case_id=case.id, channel="paytm_ticket").one().text


TAT = {
    "day_counting": "working",
    "scenarios": {
        "debited_not_credited": {"label": "Account debited but beneficiary not credited", "tat_days": 1, "compensation_per_day_inr": 100},
        "debited_no_merchant_confirmation": {"label": "Account debited but confirmation not received at merchant", "tat_days": 5, "compensation_per_day_inr": 100},
    },
}


# ============================================================================ A. duplicate detection
class TestDuplicateDetection:
    def test_exactly_at_15_minute_window_is_a_duplicate(self):
        assert len(payment_issue.find_duplicates([txn(1, 0), txn(2, 15, "failed")], 15)) == 1

    def test_one_second_past_window_is_not_a_duplicate(self):
        late = payment_issue.Txn("2", "522222222222", "medico@okaxis", 1200.0, T(2026, 11, 26, 10, 15, 1), "failed")
        assert payment_issue.find_duplicates([txn(1, 0), late], 15) == []

    def test_order_of_upload_does_not_matter(self):
        a, b = txn(1, 0, "success"), txn(2, 1, "failed")
        g1 = payment_issue.find_duplicates([a, b], 15)[0]
        g2 = payment_issue.find_duplicates([b, a], 15)[0]
        assert g1.disputed.utr == g2.disputed.utr == b.utr

    def test_paisa_level_rounding_still_matches(self):
        assert payment_issue.find_duplicates([txn(1, 0), txn(2, 1, amount=1200.004)], 15)

    def test_one_paisa_difference_is_a_different_payment(self):
        assert payment_issue.find_duplicates([txn(1, 0), txn(2, 1, amount=1200.01)], 15) == []

    def test_same_utr_twice_is_one_payment_uploaded_twice(self):
        assert payment_issue.find_duplicates([txn(1, 0, utr="511111111111"), txn(2, 0, utr="511111111111")], 15) == []

    def test_three_debits_inside_window_form_one_group(self):
        groups = payment_issue.find_duplicates([txn(1, 0), txn(2, 3, "pending"), txn(3, 6, "failed")], 15)
        assert len(groups) == 1 and len(groups[0].txns) == 3
        assert groups[0].disputed.utr == "5" + "3".zfill(11)  # the failed one is preferred over pending

    def test_two_separate_payees_give_two_groups(self):
        t = [txn(1, 0), txn(2, 1, "failed"), txn(3, 0, vpa="kirana@ybl", amount=300), txn(4, 2, "failed", vpa="kirana@ybl", amount=300)]
        assert len(payment_issue.find_duplicates(t, 15)) == 2

    @pytest.mark.xfail(strict=True, reason="BUG: retries at 0, 14 and 28 min are three debits, but grouping is anchored on the "
                                           "first txn only, so the 3rd debit (14 min after the 2nd) is missed")
    def test_chained_retries_are_all_caught(self):
        groups = payment_issue.find_duplicates([txn(1, 0), txn(2, 14), txn(3, 28)], 15)
        assert sum(len(g.txns) for g in groups) == 3

    @pytest.mark.parametrize("statuses, expected_disputed", [
        (("success", "failed"), 2),
        (("failed", "success"), 1),
        (("success", "pending"), 2),
        (("pending", "failed"), 2),   # failed beats pending
        (("success", "success"), 2),  # neither failed: dispute the later one
        (("pending", "pending"), 2),  # later pending
        (("unknown", "success"), 2),
    ])
    def test_which_debit_is_disputed(self, statuses, expected_disputed):
        g = payment_issue.find_duplicates([txn(1, 0, statuses[0]), txn(2, 1, statuses[1])], 15)[0]
        assert g.disputed.evidence_id == str(expected_disputed)
        assert g.kept.evidence_id != g.disputed.evidence_id


# ============================================================================ B. RBI TAT and bank days
class TestTurnaroundTime:
    @pytest.mark.parametrize("txn_day, expected_due, why", [
        (D(2026, 11, 26), D(2026, 11, 27), "Thu -> Fri"),
        (D(2026, 11, 27), D(2026, 11, 30), "Fri -> skip 4th Sat + Sun -> Mon"),
        (D(2026, 11, 29), D(2026, 11, 30), "Sunday txn -> Mon"),
        (D(2026, 11, 13), D(2026, 11, 16), "Fri -> skip 2nd Sat (14) + Sun -> Mon"),
        (D(2026, 11, 6), D(2026, 11, 7), "Fri -> 1st Saturday is a bank day"),
        (D(2026, 1, 24), D(2026, 1, 27), "4th Sat -> Sun -> Republic Day Mon -> Tue"),
        (D(2026, 10, 1), D(2026, 10, 3), "Thu -> Gandhi Jayanti Fri -> 1st Sat open"),
        (D(2026, 11, 23), D(2026, 11, 25), "Mon -> Guru Nanak Jayanti Tue -> Wed"),
    ])
    def test_due_date_on_indian_bank_calendar(self, txn_day, expected_due, why):
        r = payment_issue.evaluate_tat(TAT, "debited_not_credited", T.combine(txn_day, dt.time(12)), txn_day)
        assert r.due_on == expected_due, why

    def test_late_night_txn_uses_its_own_ist_date(self):
        r = payment_issue.evaluate_tat(TAT, "debited_not_credited", T(2026, 11, 26, 23, 59), D(2026, 11, 26))
        assert r.txn_date == D(2026, 11, 26) and r.due_on == D(2026, 11, 27)

    def test_on_the_due_date_itself_the_bank_still_has_time(self):
        r = payment_issue.evaluate_tat(TAT, "debited_not_credited", T(2026, 11, 26, 10), D(2026, 11, 27))
        assert r.within_window and r.days_late == 0 and r.compensation_inr == 0

    def test_compensation_is_100_per_working_day_late(self):
        # due Fri 27 Nov; as of Fri 11 Dec: Mon30 Tue1 Wed2 Thu3 Fri4 Sat5(1st, open) Mon7 Tue8 Wed9 Thu10 Fri11 = 11
        r = payment_issue.evaluate_tat(TAT, "debited_not_credited", T(2026, 11, 26, 10), D(2026, 12, 11))
        assert r.days_late == 11 and r.compensation_inr == 1100.0 and not r.within_window

    def test_merchant_confirmation_scenario_gets_5_working_days(self):
        r = payment_issue.evaluate_tat(TAT, "debited_no_merchant_confirmation", T(2026, 11, 26, 10), D(2026, 11, 26))
        assert r.tat_days == 5 and r.due_on == D(2026, 12, 3)

    def test_switching_policy_to_calendar_days_needs_no_code_change(self):
        cal = {**TAT, "day_counting": "calendar"}
        r = payment_issue.evaluate_tat(cal, "debited_not_credited", T(2026, 11, 27, 10), D(2026, 12, 1))
        assert r.due_on == D(2026, 11, 28) and r.days_late == 3 and r.day_counting == "calendar"

    def test_live_policy_file_matches_rbi_numbers(self, db):
        p = policy.get_policy(db, "rbi_tat_upi")
        assert p["scenarios"]["debited_not_credited"]["tat_days"] == 1
        assert p["scenarios"]["debited_no_merchant_confirmation"]["tat_days"] == 5
        assert {s["compensation_per_day_inr"] for s in p["scenarios"].values()} == {100}

    def test_window_passed_on_a_holiday_is_not_reported_as_zero_days_late(self):
        r = payment_issue.evaluate_tat(TAT, "debited_not_credited", T(2026, 11, 26, 10), D(2026, 11, 28))
        assert r.within_window or r.days_late >= 1

    def test_year_old_payment_compensation_maths(self):
        """Observation, not a failure: nothing flags a very old transaction or caps the claim."""
        r = payment_issue.evaluate_tat(TAT, "debited_not_credited", T(2025, 11, 26, 10), D(2026, 11, 26))
        assert r.days_late > 250 and r.compensation_inr > 25_000


# ============================================================================ C. tools and guard
class TestToolsAndGuard:
    def test_check_is_blocked_before_evidence_and_gives_a_hint(self, db):
        case = new_payment_case(db)
        res = run(db, case, "check_payment_issue")
        assert res["blocked"] and "screenshot" in res["hint"].lower()
        assert any(e.type == "tool_blocked" for e in events.list_events(db, case.id))

    def test_hold_and_fraud_only_tools_are_refused(self, db):
        case = double_debit(db)
        assert run(db, case, "request_hold")["blocked"]

    def test_single_stuck_payment_without_a_duplicate(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = new_payment_case(db)
        add_ev(db, case, "2026-11-26T10:00:00", "pending")
        res = run(db, case, "check_payment_issue")
        assert res["ok"] and not res["duplicate_debit_found"] and res["other_utr"] is None
        assert res["within_window"] and case.state == "WAITING_REFUND"

    def test_double_debit_inside_window_tells_user_to_wait_and_not_retry(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        res = run(db, case, "check_payment_issue")
        assert res["duplicate_debit_found"] and res["disputed_utr"] == "522222222222" and res["other_utr"] == "511111111111"
        assert res["refund_due_on"] == "2026-11-27" and "NOT to pay again" in res["advice"]
        assert case.state == "WAITING_REFUND"

    def test_early_complaint_refused_then_allowed_if_user_insists(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        early = run(db, case, "prepare_complaints")
        assert early["blocked"] and early["reason"] == "bank_still_has_time" and early["due_on"] == "2026-11-27"
        assert case.state == "WAITING_REFUND"
        assert run(db, case, "prepare_complaints", user_insists=True)["ok"] and case.state == "COMPLAINTS_PREPARED"

    def test_early_forced_ticket_does_not_claim_it_is_overdue(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        run(db, case, "prepare_complaints", user_insists=True)
        text = ticket_text(db, case)
        assert "0 day(s) overdue" not in text and "compensation of ₹0.00" not in text

    def test_overdue_ticket_has_utrs_due_date_and_compensation(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))  # due Fri 27 Nov -> Mon30 Tue1 Wed2 = 3 days late
        case = double_debit(db)
        res = run(db, case, "check_payment_issue")
        assert not res["within_window"] and res["days_late"] == 3 and res["compensation_inr"] == 300.0
        assert case.state == "TAT_CHECKED"
        p = run(db, case, "prepare_complaints")
        assert p["ok"] and p["prepared"] == ["paytm_ticket", "victim_summary"] and p["narrative_source"] == "template"
        text = ticket_text(db, case)
        for must in ("522222222222", "511111111111", "27 Nov 2026", "3 day(s) overdue", "₹300.00", "₹1,200.00", "medico@okaxis"):
            assert must in text, must

    def test_waiting_case_becomes_claimable_after_the_deadline(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        freeze_today(monkeypatch, D(2026, 11, 30))
        again = run(db, case, "check_payment_issue")
        assert again["ok"] and not again["within_window"] and again["compensation_inr"] == 100.0
        assert case.state == "WAITING_REFUND" and run(db, case, "prepare_complaints")["ok"]

    def test_repeat_checks_do_not_duplicate_the_deadline(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        for _ in range(3):
            run(db, case, "check_payment_issue")
        assert db.query(Deadline).filter_by(case_id=case.id, kind="refund_due").count() == 1

    def test_scenario_argument_switches_to_5_day_window_and_is_saved(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        res = run(db, case, "check_payment_issue", scenario="debited_no_merchant_confirmation")
        assert res["refund_due_on"] == "2026-12-03" and case.data["issue_scenario"] == "debited_no_merchant_confirmation"

    def test_unknown_scenario_is_refused_not_a_crash(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        res = run(db, case, "check_payment_issue", scenario="money_vanished")
        assert res["ok"] is False

    def test_both_debits_successful_asks_if_shop_got_both(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db, statuses=("success", "success"))
        assert "shop received both" in run(db, case, "check_payment_issue")["note"]

    def test_ticket_does_not_call_a_failed_debit_successful(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db, statuses=("failed", "failed"))
        run(db, case, "check_payment_issue")
        run(db, case, "prepare_complaints")
        assert "Related successful payment" not in ticket_text(db, case)

    def test_payee_upi_id_case_is_normalised(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = new_payment_case(db)
        add_ev(db, case, "2026-11-26T10:00:00", "success", utr="511111111111", vpa="Medico@OKAXIS")
        add_ev(db, case, "2026-11-26T10:01:00", "failed", utr="522222222222", vpa="medico@okaxis")
        assert run(db, case, "check_payment_issue")["duplicate_debit_found"]

    def test_utc_and_ist_screenshots_are_compared_on_the_same_clock(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = new_payment_case(db)
        add_ev(db, case, "2026-11-26T04:30:00Z", "success", utr="511111111111")   # = 10:00 IST
        add_ev(db, case, "2026-11-26T10:05:00", "failed", utr="522222222222")     # naive = IST
        assert run(db, case, "check_payment_issue")["duplicate_debit_found"]

    def test_missing_victim_details_are_listed(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db, victim_name=None, victim_mobile=None)
        run(db, case, "check_payment_issue")
        res = run(db, case, "prepare_complaints")
        assert res["error"] == "missing_facts" and {"victim_name", "victim_mobile"} <= set(res["fields"])

    def test_invented_number_in_ai_narrative_falls_back_to_template(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        liar = FakeNarrator("Rs 5000 was taken from me twice by medico@okaxis.")
        res = tools.execute(ctx(db, case, liar), "prepare_complaints", {})
        assert res["narrative_source"] == "template" and "5000" not in ticket_text(db, case)

    def test_grounded_ai_narrative_is_used(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        ok = FakeNarrator("I paid medico@okaxis Rs 1,200 and the app froze, so I paid again; UTR 522222222222 must be reversed.")
        assert tools.execute(ctx(db, case, ok), "prepare_complaints", {})["narrative_source"] == "llm"

    def test_per_day_rate_in_ai_narrative_is_rejected(self, db, monkeypatch):
        """Observation: '100 per day' is not in the allowed number set, so an accurate sentence falls back to template."""
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        n = FakeNarrator("The bank owes me Rs 300, which is Rs 100 per day for 3 days.")
        assert tools.execute(ctx(db, case, n), "prepare_complaints", {})["narrative_source"] == "template"

    def test_hindi_case_gets_hindi_summary_without_pdf(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db, language="hi")
        run(db, case, "check_payment_issue")
        run(db, case, "prepare_complaints")
        summary = db.query(Complaint).filter_by(case_id=case.id, channel="victim_summary").one()
        assert "मुआवज़ा" in summary.text and summary.pdf_path is None
        assert db.query(Complaint).filter_by(case_id=case.id, channel="paytm_ticket").one().pdf_path

    def test_escalation_works_while_waiting(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        assert run(db, case, "escalate_to_human", reason="user is upset")["ok"] and case.state == "ESCALATED"
        assert run(db, case, "check_payment_issue")["blocked"]

    def test_deadline_follows_the_disputed_debit_after_late_upload(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = new_payment_case(db)
        add_ev(db, case, "2026-11-26T23:58:00", "success", utr="511111111111")  # Thu
        run(db, case, "check_payment_issue")                                       # due Fri 27
        add_ev(db, case, "2026-11-27T00:03:00", "failed", utr="522222222222")   # Fri, 5 min later
        res = run(db, case, "check_payment_issue")                                 # disputed now Fri -> due Mon 30
        assert res["refund_due_on"] == "2026-11-30"
        dl = db.query(Deadline).filter_by(case_id=case.id, kind="refund_due").one()
        assert clock.to_ist(dl.due_at).date() == D(2026, 11, 30)

    def test_future_dated_screenshot_is_rejected(self, db):
        case = new_payment_case(db)
        future = (clock.to_ist(clock.now_utc()) + dt.timedelta(days=30)).replace(microsecond=0).isoformat()
        with pytest.raises(evidence_service.EvidenceInvalid):
            add_ev(db, case, future)


# ============================================================================ D. lifecycle
class TestLifecycle:
    def test_refund_before_evidence_is_refused(self, db):
        case = new_payment_case(db)
        with pytest.raises(states.IllegalTransition):
            scheduler.mark_refund_received(db, case)

    def test_refund_right_after_upload_is_refused(self, db):
        """Matches the UI, which hides the button in EVIDENCE_VERIFIED; the user must run the check first."""
        case = double_debit(db)
        assert case.state == "EVIDENCE_VERIFIED"
        with pytest.raises(states.IllegalTransition):
            scheduler.mark_refund_received(db, case)

    @pytest.mark.parametrize("stop_at", ["WAITING_REFUND", "COMPLAINTS_PREPARED"])
    def test_refund_closes_the_case_and_its_deadlines(self, db, monkeypatch, stop_at):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        if stop_at == "COMPLAINTS_PREPARED":
            run(db, case, "prepare_complaints", user_insists=True)
        assert case.state == stop_at
        scheduler.mark_refund_received(db, case)
        assert case.state == "RESOLVED"
        assert db.query(Deadline).filter(Deadline.case_id == case.id, Deadline.status.in_(("PENDING", "DUE"))).count() == 0

    def test_refund_cannot_be_reported_twice(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        scheduler.mark_refund_received(db, case)
        with pytest.raises(states.IllegalTransition):
            scheduler.mark_refund_received(db, case)

    def test_resolved_case_refuses_further_tools(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        scheduler.mark_refund_received(db, case)
        assert run(db, case, "prepare_complaints", user_insists=True)["blocked"]
        assert run(db, case, "get_case_status")["ok"]  # status is still readable

    def test_user_can_close_a_case_a_human_has_taken_over(self, db, monkeypatch):
        """Observation: ESCALATED -> RESOLVED is open to the user, not only to the reviewer."""
        freeze_today(monkeypatch, D(2026, 11, 26))
        case = double_debit(db)
        run(db, case, "check_payment_issue")
        run(db, case, "escalate_to_human", reason="x")
        scheduler.mark_refund_received(db, case)
        assert case.state == "RESOLVED"

    def test_refund_deadline_fires_once_with_a_reminder_message(self, db):
        now = clock.to_ist(clock.now_utc()).replace(second=0, microsecond=0)
        case = new_payment_case(db)
        add_ev(db, case, now.isoformat(), "success", utr="511111111111")
        add_ev(db, case, (now + dt.timedelta(minutes=1)).isoformat(), "failed", utr="522222222222")
        run(db, case, "check_payment_issue")
        assert scheduler.process_due_deadlines(db) == []
        clock.advance(days=10)
        assert [c["status"] for c in scheduler.process_due_deadlines(db)] == ["DUE"]
        assert scheduler.process_due_deadlines(db) == []  # not fired twice
        assert any(m.role == "system" and "Deadline reached" in m.content for m in case_service.get_messages(db, case.id))
        assert case.state == "WAITING_REFUND"  # payment issues are not auto-escalated on refund_due

    def test_deadline_after_refund_does_not_fire(self, db):
        now = clock.to_ist(clock.now_utc()).replace(second=0, microsecond=0)
        case = new_payment_case(db)
        add_ev(db, case, now.isoformat(), "failed")
        run(db, case, "check_payment_issue")
        scheduler.mark_refund_received(db, case)
        clock.advance(days=10)
        assert scheduler.process_due_deadlines(db) == []

    def test_audit_chain_is_intact_after_a_full_journey(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = double_debit(db)
        run(db, case, "prepare_complaints")             # blocked: wrong state
        run(db, case, "check_payment_issue")
        run(db, case, "prepare_complaints")
        assert events.verify_chain(db, case.id) == (True, None)
        types = [e.type for e in events.list_events(db, case.id)]
        assert "tool_blocked" in types and "complaint_prepared" in types
        assert events.replay_state(events.list_events(db, case.id)) == case.state == "COMPLAINTS_PREPARED"

    def test_payment_issue_never_writes_to_the_scam_registry(self, db):
        case = double_debit(db)
        assert not any(e.type == "registry_report_added" for e in events.list_events(db, case.id))

    def test_facts_pick_the_failed_debit_even_if_uploaded_first(self, db, monkeypatch):
        freeze_today(monkeypatch, D(2026, 12, 2))
        case = new_payment_case(db)
        add_ev(db, case, "2026-11-26T10:01:00", "failed", utr="522222222222")
        add_ev(db, case, "2026-11-26T10:00:00", "success", utr="511111111111")
        f = facts.build_facts(db, case)
        assert f.utr == "522222222222" and f.other_utr == "511111111111"


# ============================================================================ E. HTTP API
@pytest.fixture()
def api():
    engine = make_engine("sqlite://")
    create_all(engine)
    clock.reset()
    with TestClient(create_app(make_session_factory(engine), Services(fraudnet=SandboxFraudNet(), llm=ScriptedLLM([])),
                               start_scheduler=False)) as c:
        yield c
    clock.reset()


GOOD_EV = {"amount_inr": 1200, "utr": "511111111111", "payee_vpa": "medico@okaxis", "timestamp_iso": "2026-11-26T10:00:00", "status": "failed"}


class TestApi:
    @pytest.mark.parametrize("bad, field", [
        ({"utr": "51111111111"}, "utr"),                 # 11 digits
        ({"utr": "5111111111AB"}, "utr"),                # letters
        ({"amount_inr": 0}, "amount_inr"),
        ({"amount_inr": -50}, "amount_inr"),
        ({"payee_vpa": "medico-okaxis"}, "payee_vpa"),   # no @
        ({"timestamp_iso": "yesterday 10am"}, "timestamp_iso"),
        ({"status": "done"}, "status"),
    ])
    def test_manual_evidence_rejects_bad_values(self, api, bad, field):
        cid = api.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()["id"]
        r = api.post(f"/cases/{cid}/evidence/manual", json={**GOOD_EV, **bad})
        assert r.status_code == 422 and field in {i["field"] for i in r.json()["detail"]["issues"]}
        assert api.get(f"/cases/{cid}").json()["state"] == "REPORTED"

    def test_unknown_upi_handle_is_a_warning_not_a_block(self, api):
        cid = api.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()["id"]
        r = api.post(f"/cases/{cid}/evidence/manual", json={**GOOD_EV, "payee_vpa": "shop@newbank"})
        assert r.status_code == 200 and r.json()["case"]["state"] == "EVIDENCE_VERIFIED"

    def test_utr_with_spaces_is_cleaned(self, api):
        cid = api.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()["id"]
        assert api.post(f"/cases/{cid}/evidence/manual", json={**GOOD_EV, "utr": "5111 1111 1111"}).status_code == 200

    def test_demo_seed_shows_compensation_path(self, api):
        body = api.post("/demo/seed-payment-issue").json()
        assert body["tat"]["duplicate_debit_found"] and not body["tat"]["within_window"]
        assert body["tat"]["disputed_utr"] == "512345678902" and body["tat"]["compensation_inr"] > 0
        assert body["case"]["state"] == "COMPLAINTS_PREPARED"
        channels = {c["channel"] for c in body["case"]["complaints"]}
        assert channels == {"paytm_ticket", "victim_summary"}

    def test_ticket_pdf_downloads(self, api):
        case = api.post("/demo/seed-payment-issue").json()["case"]
        tid = next(c["id"] for c in case["complaints"] if c["channel"] == "paytm_ticket")
        r = api.get(f"/cases/{case['id']}/complaints/{tid}/pdf")
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")

    def test_refund_endpoint_rules(self, api):
        fraud = api.post("/cases", json={"case_type": "FRAUD"}).json()["id"]
        assert api.post(f"/cases/{fraud}/refund-received").status_code == 409
        case = api.post("/demo/seed-payment-issue").json()["case"]
        assert api.post(f"/cases/{case['id']}/refund-received").json()["state"] == "RESOLVED"
        assert api.post(f"/cases/{case['id']}/refund-received").status_code == 409
        assert api.post("/cases/doesnotexist/refund-received").status_code == 404

    def test_audit_endpoint_reports_valid_chain(self, api):
        case = api.post("/demo/seed-payment-issue").json()["case"]
        audit = api.get(f"/cases/{case['id']}/audit").json()
        assert audit["chain_ok"] is True
