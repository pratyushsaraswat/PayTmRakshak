from app import clock
from app.adapters.sandbox import SandboxFraudNet
from app.api import create_app
from app.db import create_all, make_engine, make_session_factory
from app.ports import Services
from fastapi.testclient import TestClient

from .fakes import FakeExtractor

GOOD_SHOT = {"is_payment_screenshot": True, "confidence": {"amount_inr": 0.98, "utr": 0.97, "payee_vpa": 0.96, "timestamp_iso": 0.95},
             "values": {"amount_inr": 10, "utr": "633033411045", "payee_vpa": "cashbackoffer@ybl", "timestamp_iso": "2026-11-26T18:21:00", "status": "success", "payee_name": "X"}}
INCOMPLETE_SHOT = {"is_payment_screenshot": True, "confidence": {"amount_inr": 0.98},
                   "values": {"amount_inr": 10, "utr": None, "payee_vpa": None, "timestamp_iso": "2026-11-26T18:21:00", "status": "success"}}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def build(extractor):
    engine = make_engine("sqlite://")
    create_all(engine)
    clock.reset()
    return TestClient(create_app(make_session_factory(engine), Services(extractor=extractor, fraudnet=SandboxFraudNet()), start_scheduler=False))


def test_autorun_takes_a_fraud_case_from_reported_to_complaints_prepared_with_one_call():
    with build(FakeExtractor(GOOD_SHOT)) as c:
        case = c.post("/cases", json={"case_type": "FRAUD"}).json()
        r = c.post(f"/cases/{case['id']}/demo-autorun", files={"file": ("pay.png", PNG, "image/png")})
        assert r.status_code == 200
        out = r.json()
        assert "DEMO SHORTCUT" in out["note"]
        assert out["hold"]["status"] == "hold_recorded" and out["hold"]["simulated"] is True
        assert sorted(out["complaints"]["prepared"]) == sorted(["bank", "cyber_1930", "npci", "victim_summary"])
        assert out["case"]["state"] == "COMPLAINTS_PREPARED"
        assert out["case"]["hold"] is not None and len(out["case"]["complaints"]) == 4


def test_autorun_fills_missing_victim_details_but_keeps_ones_already_set():
    with build(FakeExtractor(GOOD_SHOT)) as c:
        case = c.post("/cases", json={"case_type": "FRAUD"}).json()
        r = c.post(f"/cases/{case['id']}/demo-autorun", files={"file": ("pay.png", PNG, "image/png")}).json()
        assert r["case"]["data"]["victim_name"] == "Demo Victim"
        assert r["case"]["data"]["victim_mobile"] == "9876543210"
        audit = c.get(f"/cases/{case['id']}/audit").json()
        detail_events = [e for e in audit["events"] if e["type"] == "details_updated"]
        assert any(e["actor"] == "demo-autorun" for e in detail_events)


def test_autorun_rejects_non_fraud_cases():
    with build(FakeExtractor(GOOD_SHOT)) as c:
        case = c.post("/cases", json={"case_type": "PAYMENT_ISSUE"}).json()
        r = c.post(f"/cases/{case['id']}/demo-autorun", files={"file": ("pay.png", PNG, "image/png")})
        assert r.status_code == 400


def test_autorun_without_an_extractor_says_so():
    with build(None) as c:
        case = c.post("/cases", json={"case_type": "FRAUD"}).json()
        r = c.post(f"/cases/{case['id']}/demo-autorun", files={"file": ("pay.png", PNG, "image/png")})
        assert r.status_code == 503


def test_autorun_reports_which_fields_it_could_not_auto_confirm():
    """Mirrors the real screenshot the user is demoing with: no visible UPI ID / incomplete fields."""
    with build(FakeExtractor(INCOMPLETE_SHOT)) as c:
        case = c.post("/cases", json={"case_type": "FRAUD"}).json()
        r = c.post(f"/cases/{case['id']}/demo-autorun", files={"file": ("pay.png", PNG, "image/png")})
        assert r.status_code == 422
        detail = r.json()["detail"]
        assert detail["stage"] == "confirm"
        fields = {i["field"] for i in detail["issues"]}
        assert "utr" in fields and "payee_vpa" in fields
        assert detail["case"]["id"] == case["id"]  # the case is still returned so the UI can open it for manual fixing
