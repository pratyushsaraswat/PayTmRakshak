import pytest
from fastapi.testclient import TestClient

from app import clock
from app.adapters.sandbox import SandboxFraudNet
from app.api import create_app
from app.db import create_all, make_engine, make_session_factory
from app.ports import Services

from .fakes import FakeExtractor, ScriptedLLM

SHOT = {"is_payment_screenshot": True, "confidence": {"amount_inr": 0.98, "utr": 0.97, "payee_vpa": 0.96, "timestamp_iso": 0.95},
        "values": {"amount_inr": 4900, "utr": "412345678901", "payee_vpa": "scammer@ybl", "timestamp_iso": "2026-11-26T10:12:00", "status": "success", "payee_name": "X"}}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def build(services):
    engine = make_engine("sqlite://")
    create_all(engine)
    clock.reset()
    return TestClient(create_app(make_session_factory(engine), services, start_scheduler=False))


@pytest.fixture()
def client():
    with build(Services(extractor=FakeExtractor(SHOT), fraudnet=SandboxFraudNet(), llm=ScriptedLLM([]))) as c:
        yield c


def tu(i, name, **inp):
    return {"type": "tool_use", "id": i, "name": name, "input": inp}


def test_health_and_public_config(client):
    assert client.get("/health").json() == {"ok": True}
    cfg = client.get("/config/public").json()
    assert "sandbox_notice" in cfg and cfg["live"] == {}


def test_unknown_case_is_404_and_bad_type_is_422(client):
    assert client.get("/cases/nope").status_code == 404
    assert client.post("/cases", json={"case_type": "NOPE"}).status_code == 422


def test_full_fraud_journey(client):
    case = client.post("/cases", json={"language": "hi", "case_type": "FRAUD", "reporter_id": "dev-1"}).json()
    cid = case["id"]
    assert case["state"] == "REPORTED" and case["missing"]

    up = client.post(f"/cases/{cid}/evidence", files={"file": ("pay.png", PNG, "image/png")}).json()
    assert up["issues"] == [] and up["case"]["state"] == "REPORTED"  # extraction alone moves nothing
    eid = up["evidence_id"]
    assert client.get(f"/cases/{cid}/evidence/{eid}/image").status_code == 200

    conf = client.post(f"/cases/{cid}/evidence/{eid}/confirm", json={"values": {}}).json()
    assert conf["state"] == "EVIDENCE_VERIFIED"

    llm = client.app.state.services.llm
    llm.turns = [
        [tu("1", "set_case_details", victim_name="Asha Verma", victim_mobile="9876543210", victim_bank="State Bank of India",
            scam_type="collect_request_approved", authorised_by_victim=False,
            story_summary="A caller asked me to approve a request to receive a refund and Rs 4900 left my account."), tu("2", "request_hold")],
        [tu("3", "prepare_complaints")],
        [{"type": "text", "text": "Ab 1930 par turant call kijiye."}],
    ]
    r = client.post(f"/cases/{cid}/messages", json={"text": "Maine screenshot confirm kar diya"}).json()
    case = r["case"]
    assert case["state"] == "COMPLAINTS_PREPARED" and case["hold"]["simulated"] is True
    assert {c["channel"] for c in case["complaints"]} == {"bank", "cyber_1930", "npci", "victim_summary"}
    assert case["timers"]["to_complaints"] is not None
    assert {d["kind"] for d in case["deadlines"]} == {"bank_ack_followup", "reversal_due"}

    bank = next(c for c in case["complaints"] if c["channel"] == "bank")
    assert client.post(f"/cases/{cid}/complaints/{bank['id']}/filed", json={"reference": "BANK-123"}).status_code == 409  # approve first
    assert client.post(f"/cases/{cid}/complaints/{bank['id']}/approve").status_code == 200
    filed = client.post(f"/cases/{cid}/complaints/{bank['id']}/filed", json={"reference": "SBI-REF-123"}).json()
    assert filed["state"] == "TRACKING"
    assert next(c for c in filed["complaints"] if c["id"] == bank["id"])["user_reference"] == "SBI-REF-123"

    pdf = client.get(f"/cases/{cid}/complaints/{bank['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    audit = client.get(f"/cases/{cid}/audit").json()
    assert audit["chain_ok"] and audit["state_matches_log"] and audit["events"][0]["type"] == "case_created"
    assert client.get("/registry/scammer@ybl").json()["status"] == "none"  # one reporter is not a public warning

    resolved = client.post(f"/cases/{cid}/mark-resolved", json={"note": "money recovered"}).json()
    assert resolved["state"] == "RESOLVED"
    assert client.post(f"/cases/{cid}/mark-resolved").status_code == 409  # already resolved, not reachable again


def test_mark_resolved_is_rejected_too_early_in_a_fraud_case(client):
    cid = client.post("/cases", json={"case_type": "FRAUD"}).json()["id"]
    assert client.post(f"/cases/{cid}/mark-resolved").status_code == 409  # REPORTED has no path to RESOLVED


def test_mark_resolved_works_for_a_payment_issue_case_too(client):
    cid = client.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()["id"]
    for i, (utr, status) in enumerate((("411111111111", "success"), ("422222222222", "failed"))):
        client.post(f"/cases/{cid}/evidence/manual", json={
            "amount_inr": 500, "utr": utr, "payee_vpa": "shop@okaxis", "timestamp_iso": f"2026-11-15T10:0{i}:00", "status": status})
    llm = client.app.state.services.llm
    llm.turns = [[tu("1", "check_payment_issue")], [{"type": "text", "text": "Checked."}]]
    case = client.post(f"/cases/{cid}/messages", json={"text": "status?"}).json()["case"]
    assert case["state"] == "TAT_CHECKED"  # RESOLVED is reachable from here per the PAYMENT_ISSUE graph
    r = client.post(f"/cases/{cid}/mark-resolved").json()
    assert r["state"] == "RESOLVED"


def test_admin_cases_lists_every_case_newest_first(client):
    a = client.post("/cases", json={"case_type": "FRAUD"}).json()["id"]
    b = client.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()["id"]
    rows = client.get("/admin/cases").json()
    ids = [r["id"] for r in rows]
    assert ids.index(b) < ids.index(a)  # newest (b) comes first
    row_a = next(r for r in rows if r["id"] == a)
    assert row_a["case_type"] == "FRAUD" and row_a["state"] == "REPORTED" and row_a["victim_name"] is None


def test_registry_warning_appears_after_three_real_reporters(client):
    for n in range(3):
        cid = client.post("/cases", json={"reporter_id": f"person-{n}"}).json()["id"]
        r = client.post(f"/cases/{cid}/evidence/manual", json={"amount_inr": 500 + n, "utr": f"41234567890{n}", "payee_vpa": "scammer@ybl", "timestamp_iso": "2026-11-26T10:00:00"})
        assert r.status_code == 200
    view = client.get("/registry/scammer@ybl").json()
    assert view["status"] == "reported" and view["reporters"] == 3
    chk = client.post("/check", json={"upi_id": "scammer@ybl"}).json()
    assert chk["band"] == "yellow" and chk["registry"]["reporters"] == 3
    rv = client.post("/admin/registry/scammer@ybl/review", json={"reviewer": "priya", "decision": "confirmed"}).json()
    assert rv["status"] == "confirmed"
    assert client.post("/check", json={"upi_id": "scammer@ybl"}).json()["band"] == "red"


def test_manual_evidence_validation_errors_are_422(client):
    cid = client.post("/cases", json={}).json()["id"]
    r = client.post(f"/cases/{cid}/evidence/manual", json={"amount_inr": 100, "utr": "12", "payee_vpa": "bad", "timestamp_iso": "2026-11-26T10:00:00"})
    assert r.status_code == 422 and {i["field"] for i in r.json()["detail"]["issues"]} == {"utr", "payee_vpa"}
    assert client.get(f"/cases/{cid}").json()["evidence"] == []  # rolled back, nothing half-saved


def test_upload_rejects_non_images(client):
    cid = client.post("/cases", json={}).json()["id"]
    assert client.post(f"/cases/{cid}/evidence", files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 415


def test_without_api_key_ai_features_say_so_and_manual_entry_still_works():
    with build(Services(fraudnet=SandboxFraudNet())) as c:
        cid = c.post("/cases", json={}).json()["id"]
        r = c.post(f"/cases/{cid}/messages", json={"text": "help"})
        assert r.status_code == 503 and "LLM key" in r.json()["detail"]
        assert c.post(f"/cases/{cid}/evidence", files={"file": ("a.png", PNG, "image/png")}).status_code == 503
        assert c.post(f"/cases/{cid}/evidence/manual", json={"amount_inr": 10, "utr": "412345678901", "payee_vpa": "a@ybl", "timestamp_iso": "2026-11-26T10:00:00"}).status_code == 200
        chk = c.post("/check", json={"message": "Approve the request and enter UPI PIN to receive cashback"}).json()
        assert chk["band"] == "red" and any("LLM key" in n for n in chk["not_checked"])


def test_payment_issue_journey_with_demo_clock(client):
    import datetime as dt
    cid = client.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()["id"]
    now = clock.to_ist(clock.now_utc()).replace(second=0, microsecond=0)
    for i, (utr, status) in enumerate((("411111111111", "success"), ("422222222222", "failed"))):
        stamp = (now + dt.timedelta(minutes=i)).isoformat()
        assert client.post(f"/cases/{cid}/evidence/manual", json={"amount_inr": 1200, "utr": utr, "payee_vpa": "medico@okaxis", "timestamp_iso": stamp, "status": status}).status_code == 200
    llm = client.app.state.services.llm
    save = tu("1", "set_case_details", victim_name="Ravi Kumar", victim_mobile="9811111111", story_summary="I paid a shop, the app froze, I paid again and was debited twice.")
    llm.turns = [[save, tu("2", "check_payment_issue")], [{"type": "text", "text": "Please wait, do not pay again."}]]
    first = client.post(f"/cases/{cid}/messages", json={"text": "do baar paise kat gaye"}).json()["case"]
    assert first["state"] == "WAITING_REFUND" and any(d["kind"] == "refund_due" for d in first["deadlines"])

    assert client.post("/admin/clock/advance", json={"days": 10}).json()["demo_clock_offset_hours"] == 240.0
    assert client.get(f"/cases/{cid}").json()["demo_clock_offset_hours"] == 240.0
    assert client.post("/admin/process-deadlines").json()["changed"][0]["kind"] == "refund_due"
    llm.turns = [[tu("3", "prepare_complaints")], [{"type": "text", "text": "Ticket taiyaar hai."}]]
    done = client.post(f"/cases/{cid}/messages", json={"text": "refund nahi aaya"}).json()["case"]
    assert done["state"] == "COMPLAINTS_PREPARED"
    ticket = next(c for c in done["complaints"] if c["channel"] == "paytm_ticket")["text"]
    assert "compensation" in ticket.lower() and "422222222222" in ticket
    assert client.post("/admin/clock/reset").status_code == 200


def test_user_can_ask_for_a_human_and_admin_sees_the_brief(client):
    cid = client.post("/cases", json={}).json()["id"]
    assert client.post(f"/cases/{cid}/escalate", json={"reason": "I want to talk to someone"}).json()["state"] == "ESCALATED"
    assert client.post(f"/cases/{cid}/escalate", json={}).status_code == 409
    queue = client.get("/admin/handoffs").json()
    assert queue[0]["case_id"] == cid and queue[0]["brief"]["handoff_reason"] == "I want to talk to someone"


def test_reviewer_can_resolve_a_handed_off_case_and_it_leaves_the_queue(client):
    cid = client.post("/cases", json={}).json()["id"]
    client.post(f"/cases/{cid}/escalate", json={"reason": "I want to talk to someone"})

    assert client.post(f"/admin/handoffs/{cid}/resolve", json={"resolver": ""}).status_code == 422  # named resolver required
    r = client.post(f"/admin/handoffs/{cid}/resolve", json={"resolver": "Riya (Paytm support)", "note": "refunded manually"})
    assert r.status_code == 200 and r.json()["case"]["state"] == "RESOLVED"

    queue = client.get("/admin/handoffs").json()
    assert all(row["case_id"] != cid for row in queue)  # cleared from the queue

    assert client.post(f"/admin/handoffs/{cid}/resolve", json={"resolver": "Riya"}).status_code == 409  # already resolved


def test_high_value_hold_waits_for_named_reviewer(client):
    cid = client.post("/cases", json={}).json()["id"]
    client.post(f"/cases/{cid}/evidence/manual", json={"amount_inr": 80000, "utr": "412345678901", "payee_vpa": "scammer@ybl", "timestamp_iso": "2026-11-26T10:00:00"})
    llm = client.app.state.services.llm
    llm.turns = [[tu("1", "request_hold")], [{"type": "text", "text": "A reviewer must approve this."}]]
    case = client.post(f"/cases/{cid}/messages", json={"text": "freeze it"}).json()["case"]
    assert case["state"] == "EVIDENCE_VERIFIED" and case["approvals"][0]["status"] == "PENDING"
    assert client.get("/admin/approvals").json()[0]["case_id"] == cid
    assert client.post(f"/cases/{cid}/approvals/1/decide", json={"approve": True, "approver": " "}).status_code == 422
    ok = client.post(f"/cases/{cid}/approvals/1/decide", json={"approve": True, "approver": "meera"}).json()
    assert ok["case"]["state"] == "HOLD_REQUESTED" and ok["case"]["hold"]["simulated"] is True


def test_admin_token_is_enforced_when_configured(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    assert client.get("/admin/registry").status_code == 401
    assert client.get("/admin/registry", headers={"X-Admin-Token": "s3cret"}).status_code == 200
    assert client.post("/check", json={}).status_code == 422
