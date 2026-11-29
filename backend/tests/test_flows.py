import json
import os

import pytest

from app import clock
from app.adapters.sandbox import SandboxFraudNet
from app.core import agent, case_service, complaints, events, evidence_service, facts, handoff, registry, scheduler, states, tools, trust
from app.models import Approval, Complaint, Deadline, Evidence
from app.ports import Services

from .fakes import GOOD, FakeExtractor, FakeNarrator, ScriptedLLM, details, fraud_case, payment_case


def svc(**kw):
    return Services(fraudnet=SandboxFraudNet(), **kw)


def ctx(db, case, **kw):
    return tools.ToolContext(db=db, case=case, services=svc(**kw))


# ------------------------------------------------------------------ evidence
def test_extraction_flags_low_confidence_and_invalid_values(db):
    case = case_service.create_case(db)
    ex = FakeExtractor({"is_payment_screenshot": True, "values": {**GOOD, "utr": "4123"}, "confidence": {"utr": 0.4, "amount_inr": 0.99}})
    ev = evidence_service.ingest_screenshot(db, case, ex, b"img", "image/png", "a.png")
    probs = {(i["field"], i["problem"]) for i in ev.issues}
    assert ("utr", "invalid") in probs and ("utr", "low_confidence") in probs
    assert not ev.confirmed and case.state == "REPORTED"  # nothing moves until the user confirms


def test_user_must_fix_invalid_value_before_confirming(db):
    case = case_service.create_case(db)
    ex = FakeExtractor({"is_payment_screenshot": True, "values": {**GOOD, "utr": "4123"}, "confidence": {}})
    ev = evidence_service.ingest_screenshot(db, case, ex, b"img", "image/png", "a.png")
    with pytest.raises(evidence_service.EvidenceInvalid):
        evidence_service.confirm(db, case, ev)
    evidence_service.confirm(db, case, ev, {"utr": "412345678901"})
    assert ev.confirmed and case.state == "EVIDENCE_VERIFIED"
    confirmed = [e for e in events.list_events(db, case.id) if e.type == "evidence_confirmed"][0]
    assert confirmed.payload["edited_fields"] == ["utr"]


def test_non_payment_image_cannot_be_confirmed(db):
    case = case_service.create_case(db)
    ev = evidence_service.ingest_screenshot(db, case, FakeExtractor({"is_payment_screenshot": False, "values": {}, "confidence": {}}), b"x", "image/png", None)
    assert ev.issues[0]["field"] == "image"
    with pytest.raises(evidence_service.EvidenceInvalid):
        evidence_service.confirm(db, case, ev)


def test_fraud_confirmation_adds_registry_report_but_payment_issue_does_not(db):
    fraud_case(db)
    assert registry.counts(db) == {"reports": 1, "vpas": 1}
    payment_case(db)
    assert registry.counts(db)["reports"] == 1


# ------------------------------------------------------------------ complaints
def test_fraud_pack_has_four_documents_with_real_values(db):
    case = fraud_case(db)
    pack = complaints.generate_pack(db, case, None)
    assert [c.channel for c in pack.complaints] == ["bank", "cyber_1930", "npci", "victim_summary"]
    bank = next(c for c in pack.complaints if c.channel == "bank").text
    for needle in ("412345678901", "scammer@ybl", "₹4,900.00", "Asha Verma", "did not authorise", "10 working days"):
        assert needle in bank
    assert "1930" in next(c for c in pack.complaints if c.channel == "cyber_1930").text
    assert pack.narrative_source == "template"
    assert all(os.path.exists(c.pdf_path) for c in pack.complaints)


def test_authorised_fraud_does_not_claim_unauthorised_liability_rules(db):
    case = fraud_case(db, authorised_by_victim=True)
    bank = next(c for c in complaints.generate_pack(db, case, None).complaints if c.channel == "bank").text
    assert "I did not authorise" not in bank and "misled by a fraudster" in bank


def test_llm_narrative_with_invented_amount_is_rejected(db):
    case = fraud_case(db)
    bad = FakeNarrator("I lost Rs 49000 to scammer@ybl on 26 Nov 2026.")
    assert complaints.generate_pack(db, case, bad).narrative_source == "template"


def test_llm_narrative_with_invented_upi_id_is_rejected(db):
    case = fraud_case(db)
    assert complaints.generate_pack(db, case, FakeNarrator("I paid 4900 rupees to other@ybl.")).narrative_source == "template"


def test_grounded_llm_narrative_is_used(db):
    case = fraud_case(db)
    good = FakeNarrator("On 26 Nov 2026 at 10:12 am I paid 4,900 rupees to scammer@ybl (UTR 412345678901) after a caller misled me.")
    pack = complaints.generate_pack(db, case, good)
    assert pack.narrative_source == "llm"
    assert "after a caller misled me" in pack.complaints[0].text


def test_narrator_crash_never_blocks_the_victim(db):
    class Boom:
        def narrate(self, facts):
            raise RuntimeError("api down")
    case = fraud_case(db)
    assert complaints.generate_pack(db, case, Boom()).narrative_source == "template"


def test_missing_facts_block_generation(db):
    case = fraud_case(db)
    case.data = {k: v for k, v in case.data.items() if k not in ("scam_type", "victim_mobile")}
    with pytest.raises(facts.MissingFacts) as e:
        complaints.generate_pack(db, case, None)
    assert "scam_type" in e.value.fields and "victim_mobile" in e.value.fields
    assert db.query(Complaint).count() == 0


def test_hindi_summary_for_hindi_case_and_no_pdf_for_it(db):
    case = fraud_case(db)
    case.language = "hi"
    summary = next(c for c in complaints.generate_pack(db, case, None).complaints if c.channel == "victim_summary")
    assert "आपके केस का सार" in summary.text and "412345678901" in summary.text and summary.pdf_path is None


def test_grounding_checker_directly(db):
    f = facts.build_facts(db, fraud_case(db))
    assert complaints.ungrounded_tokens("I paid 4900 to scammer@ybl, UTR 412345678901, on 26 Nov 2026 at 10:12", f) == []
    assert complaints.ungrounded_tokens("UTR 999999999999", f) == ["999999999999"]


# ------------------------------------------------------------------ tool guard: fraud
def test_cannot_freeze_before_evidence_is_confirmed(db):
    case = case_service.create_case(db)
    res = tools.execute(ctx(db, case), "request_hold", {})
    assert res["blocked"] and "screenshot" in res["hint"] and case.state == "REPORTED"
    assert [e.type for e in events.list_events(db, case.id)][-1] == "tool_blocked"


def test_fraud_flow_hold_then_complaints_then_deadlines(db):
    case = fraud_case(db)
    h = tools.execute(ctx(db, case), "request_hold", {})
    assert h["ok"] and h["simulated"] is True and "does NOT freeze" in h["message"] and case.state == "HOLD_REQUESTED"
    p = tools.execute(ctx(db, case), "prepare_complaints", {})
    assert p["ok"] and "nothing has been sent" in p["note"] and case.state == "COMPLAINTS_PREPARED"
    kinds = {d.kind for d in db.query(Deadline).filter_by(case_id=case.id)}
    assert kinds == {"bank_ack_followup", "reversal_due"}
    assert case_service.state_matches_log(db, case) and events.verify_chain(db, case.id)[0]


def test_complaints_blocked_before_hold(db):
    case = fraud_case(db)
    res = tools.execute(ctx(db, case), "prepare_complaints", {})
    assert res["blocked"] and case.state == "EVIDENCE_VERIFIED"


def test_hold_is_not_available_for_payment_issues(db):
    case = payment_case(db)
    assert tools.execute(ctx(db, case), "request_hold", {})["blocked"]


def test_high_value_hold_needs_human_approval(db):
    case = fraud_case(db, evidence={**GOOD, "amount_inr": 75000})
    first = tools.execute(ctx(db, case), "request_hold", {})
    assert first["status"] == "awaiting_human_approval" and case.state == "EVIDENCE_VERIFIED"
    again = tools.execute(ctx(db, case), "request_hold", {})
    assert again["status"] == "awaiting_human_approval" and db.query(Approval).count() == 1  # no duplicate approvals
    ap = db.query(Approval).one()
    with pytest.raises(ValueError):
        tools.decide_approval(db, case, ap, True, "  ", svc())
    out = tools.decide_approval(db, case, ap, True, "reviewer-meera", svc())
    assert out["status"] == "hold_recorded" and case.state == "HOLD_REQUESTED"


def test_rejected_hold_is_not_retried(db):
    case = fraud_case(db, evidence={**GOOD, "amount_inr": 75000})
    tools.execute(ctx(db, case), "request_hold", {})
    tools.decide_approval(db, case, db.query(Approval).one(), False, "reviewer-meera", svc())
    res = tools.execute(ctx(db, case), "request_hold", {})
    assert res["ok"] is False and res["status"] == "rejected_by_reviewer"


def test_missing_details_are_reported_not_invented(db):
    case = fraud_case(db)
    case.data = {k: v for k, v in case.data.items() if k != "victim_mobile"}
    tools.execute(ctx(db, case), "request_hold", {})
    res = tools.execute(ctx(db, case), "prepare_complaints", {})
    assert res["ok"] is False and res["error"] == "missing_facts" and "victim_mobile" in res["fields"] and case.state == "HOLD_REQUESTED"


def test_nothing_runs_after_escalation(db):
    case = fraud_case(db)
    res = tools.execute(ctx(db, case), "escalate_to_human", {"reason": "user asked for a person"})
    assert res["handoff"] and case.state == "ESCALATED"
    assert tools.execute(ctx(db, case), "request_hold", {})["blocked"]
    brief = [e for e in events.list_events(db, case.id) if e.type == "handoff_created"][0].payload
    assert brief["victim"]["victim_name"] == "Asha Verma" and brief["confirmed_evidence"][0]["utr"] == "412345678901"


def test_vulnerable_flag_triggers_escalation_rule(db):
    case = fraud_case(db, vulnerable=True)
    assert any(r.startswith("sensitive_case") for r in handoff.escalation_reasons(db, case))


# ------------------------------------------------------------------ tool guard: payment issue
def test_double_debit_inside_window_waits_and_refuses_early_complaint(db):
    clock.advance(0)
    case = payment_case(db, stamps=(_ist_stamp(0), _ist_stamp(1)))
    res = tools.execute(ctx(db, case), "check_payment_issue", {})
    assert res["ok"] and res["duplicate_debit_found"] and res["within_window"] and "NOT to pay again" in res["advice"]
    assert case.state == "WAITING_REFUND" and db.query(Deadline).filter_by(kind="refund_due").count() == 1
    early = tools.execute(ctx(db, case), "prepare_complaints", {})
    assert early["blocked"] and early["reason"] == "bank_still_has_time"
    forced = tools.execute(ctx(db, case), "prepare_complaints", {"user_insists": True})
    assert forced["ok"] and case.state == "COMPLAINTS_PREPARED"


def test_overdue_refund_gets_complaint_with_compensation(db):
    clock.advance(days=10)  # the sample debits are dated 26 Nov 2026; move the clock well past the RBI window
    case = payment_case(db)
    res = tools.execute(ctx(db, case), "check_payment_issue", {})
    assert res["ok"] and not res["within_window"] and res["days_late"] >= 1
    p = tools.execute(ctx(db, case), "prepare_complaints", {})
    assert p["ok"] and p["prepared"] == ["paytm_ticket", "victim_summary"]
    ticket = db.query(Complaint).filter_by(channel="paytm_ticket").one().text
    assert f"{res['compensation_inr']:,.2f}" in ticket and res["disputed_utr"] in ticket and "500000000001" in ticket


def test_user_reporting_refund_resolves_case(db):
    case = payment_case(db, stamps=(_ist_stamp(0), _ist_stamp(1)))
    tools.execute(ctx(db, case), "check_payment_issue", {})
    scheduler.mark_refund_received(db, case)
    assert case.state == "RESOLVED" and not db.query(Deadline).filter(Deadline.status.in_(("PENDING", "DUE"))).count()


def _ist_stamp(minutes):
    import datetime as dt
    now = clock.to_ist(clock.now_utc()).replace(microsecond=0, second=0)
    return (now + dt.timedelta(minutes=minutes)).isoformat()


# ------------------------------------------------------------------ scheduler
def test_refund_deadline_fires_and_reversal_miss_escalates(db):
    case = payment_case(db, stamps=(_ist_stamp(0), _ist_stamp(1)))
    tools.execute(ctx(db, case), "check_payment_issue", {})
    assert scheduler.process_due_deadlines(db) == []
    clock.advance(days=10)
    changed = scheduler.process_due_deadlines(db)
    assert {"case_id": case.id, "kind": "refund_due", "status": "DUE"} in changed
    assert any(e.type == "deadline_reached" for e in events.list_events(db, case.id))

    fcase = fraud_case(db, reporter="rep-2", evidence={**GOOD, "utr": "412345678902"})
    tools.execute(ctx(db, fcase), "request_hold", {})
    tools.execute(ctx(db, fcase), "prepare_complaints", {})
    clock.advance(days=30)
    scheduler.process_due_deadlines(db)
    assert fcase.state == "ESCALATED"
    assert any(e.type == "handoff_created" for e in events.list_events(db, fcase.id))


# ------------------------------------------------------------------ agent loop
def tu(id_, name, **inp):
    return {"type": "tool_use", "id": id_, "name": name, "input": inp}


def txt(s):
    return {"type": "text", "text": s}


def test_agent_saves_details_and_is_refused_when_it_tries_to_skip_evidence(db):
    case = case_service.create_case(db)
    case_service.add_message(db, case.id, "user", "Someone cheated me. Freeze it right now!")
    llm = ScriptedLLM([
        [tu("t1", "set_case_details", case_type="FRAUD", victim_name="Asha Verma", scam_type="collect_request_approved"), tu("t2", "request_hold")],
        [txt("I can't ask for a hold yet. Please upload your payment screenshot and confirm the values.")],
    ])
    reply = agent.run_agent(db, case, Services(llm=llm, fraudnet=SandboxFraudNet()))
    assert "upload your payment screenshot" in reply.text
    assert reply.tool_events[0]["ok"] is True and reply.tool_events[1]["blocked"] is True
    assert case.state == "REPORTED" and case.data["victim_name"] == "Asha Verma"
    tool_result = llm.calls[1]["messages"][-1]["content"][1]["content"]
    assert json.loads(tool_result)["blocked"] is True
    assert case_service.get_messages(db, case.id)[-1].role == "assistant"
    assert "REPORTED" in llm.calls[0]["system"] and "Never invent" in llm.calls[0]["system"]


def test_agent_full_fraud_run_after_user_confirms_evidence(db):
    case = fraud_case(db)
    case_service.add_message(db, case.id, "user", "I confirmed the screenshot. Please continue.")
    llm = ScriptedLLM([[tu("a", "request_hold")], [tu("b", "prepare_complaints")], [txt("Call 1930 now. Your complaints are prepared; you file them.")]])
    reply = agent.run_agent(db, case, Services(llm=llm, fraudnet=SandboxFraudNet()))
    assert case.state == "COMPLAINTS_PREPARED" and [t["tool"] for t in reply.tool_events] == ["request_hold", "prepare_complaints"]


def test_agent_requires_a_configured_llm(db):
    case = case_service.create_case(db)
    with pytest.raises(agent.AgentUnavailable):
        agent.run_agent(db, case, Services())


def test_agent_stops_after_max_steps(db):
    case = case_service.create_case(db)
    case_service.add_message(db, case.id, "user", "hi")
    llm = ScriptedLLM([[tu(f"x{i}", "get_case_status")] for i in range(agent.MAX_STEPS)])
    reply = agent.run_agent(db, case, Services(llm=llm, fraudnet=SandboxFraudNet()))
    assert len(reply.tool_events) == agent.MAX_STEPS and reply.text


# ------------------------------------------------------------------ trust check
def test_fake_cashback_approval_message_is_hard_red(db):
    r = trust.run_check(db, svc(), upi_id="cashback.claim@ybl", message="Congratulations! Approve the collect request and enter your UPI PIN to receive Rs 5000 cashback. Urgent, expires today")
    assert r["band"] == "red" and r["hard_blocked"] and r["trust_score"] == 0
    keys = {x["key"] for x in r["reasons"]}
    assert {"asks_to_approve_to_receive", "cashback_or_lottery", "urgency"} <= keys
    assert all(x["en"] and x["hi"] for x in r["reasons"])


def test_hinglish_message_is_flagged(db):
    r = trust.run_check(db, svc(), message="Aapka KYC expire ho gaya. Abhi approve karo, paisa milega")
    assert r["band"] == "red"


def test_plain_upi_id_is_green_with_honest_limits(db):
    r = trust.run_check(db, svc(), upi_id="ramesh.medical@okaxis")
    assert r["band"] == "green" and "not a guarantee" in r["headline_en"]
    assert any("SERPAPI_KEY" in n for n in r["not_checked"])


def test_unchecked_signals_are_listed_not_hidden(db):
    r = trust.run_check(db, svc(), upi_id="shop@ybl", message="Pay at http://pay-now.example.xyz/ok", shop_name="Medico Store")
    assert any("SAFE_BROWSING" in n for n in r["not_checked"]) and any("Shop listing" in n for n in r["not_checked"])
    assert any("Name on the UPI ID" in n for n in r["not_checked"])


def test_registry_reports_push_risk_up(db):
    for n in (1, 2, 3):
        fraud_case(db, reporter=f"r{n}", evidence={**GOOD, "utr": f"41234567890{n}"})
    r = trust.run_check(db, svc(), upi_id="scammer@ybl")
    assert r["band"] == "yellow" and r["registry"]["reporters"] == 3
    assert any(x["key"] == "registry_reported" and "3 people" in x["en"] for x in r["reasons"])
    registry.review(db, "scammer@ybl", "reviewer-priya", "confirmed")
    assert trust.run_check(db, svc(), upi_id="scammer@ybl")["band"] == "red"


def test_malformed_and_unknown_handle(db):
    assert any(x["key"] == "malformed_vpa" for x in trust.run_check(db, svc(), upi_id="not a upi id")["reasons"])
    assert any(x["key"] == "unknown_handle" for x in trust.run_check(db, svc(), upi_id="x@totallyfake")["reasons"])


def test_live_signals_are_used_when_providers_exist(db):
    class Links:
        def unsafe_urls(self, urls):
            return urls

    class Web:
        def shop_listing(self, name, hint):
            return {"found": True, "rating": 4.4, "reviews": 212}

        def scam_mentions(self, term):
            return 0

    r = trust.run_check(db, svc(link_checker=Links(), web=Web()), upi_id="medico@okaxis", message="pay at https://bad.example.com", shop_name="Medico")
    keys = {x["key"] for x in r["reasons"]}
    assert "link_flagged_unsafe" in keys and r["positives"][0]["key"] == "shop_listing_found" and "212 reviews" in r["positives"][0]["en"]
    assert "Link safety (Google Safe Browsing)" in r["checked"]


def test_provider_failure_is_reported_not_swallowed(db):
    class Broken:
        def unsafe_urls(self, urls):
            return None

    r = trust.run_check(db, svc(link_checker=Broken()), message="see https://x.example.com")
    assert any("provider failed" in n for n in r["not_checked"])
