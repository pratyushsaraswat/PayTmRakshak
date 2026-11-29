"""The three "instant example" buttons must work with ZERO LLM configured (Services() below has
no llm/extractor/message_analyzer at all), since that's the whole point: a judge can see a full
result even if the AI key has no credit, quota or network."""
from app import clock
from app.adapters.sandbox import SandboxFraudNet
from app.api import create_app
from app.db import create_all, make_engine, make_session_factory
from app.ports import Services
from fastapi.testclient import TestClient


def build():
    engine = make_engine("sqlite://")
    create_all(engine)
    clock.reset()
    return TestClient(create_app(make_session_factory(engine), Services(fraudnet=SandboxFraudNet()), start_scheduler=False))


def test_seed_fraud_reaches_complaints_prepared_with_no_llm_configured():
    with build() as c:
        r = c.post("/demo/seed-fraud")
        assert r.status_code == 200
        out = r.json()
        assert "INSTANT EXAMPLE" in out["note"]
        assert out["hold"]["status"] == "hold_recorded" and out["hold"]["simulated"] is True
        assert sorted(out["complaints"]["prepared"]) == sorted(["bank", "cyber_1930", "npci", "victim_summary"])
        assert out["case"]["state"] == "COMPLAINTS_PREPARED"
        assert out["case"]["data"]["victim_name"] == "Demo Victim"


def test_seed_payment_issue_shows_the_compensation_path_immediately():
    with build() as c:
        r = c.post("/demo/seed-payment-issue")
        assert r.status_code == 200
        out = r.json()
        assert out["tat"]["within_window"] is False  # the fixture dates are deliberately past the TAT
        assert out["tat"]["compensation_inr"] > 0
        assert out["case"]["state"] == "COMPLAINTS_PREPARED"
        assert len(out["case"]["complaints"]) >= 1


def test_seeding_twice_creates_two_independent_cases():
    with build() as c:
        a = c.post("/demo/seed-fraud").json()["case"]["id"]
        b = c.post("/demo/seed-fraud").json()["case"]["id"]
        assert a != b


def test_check_example_message_triggers_a_red_verdict_with_no_llm_configured():
    with build() as c:
        msg = c.get("/demo/check-example").json()["message"]
        assert msg
        result = c.post("/check", json={"message": msg}).json()
        assert result["band"] == "red"
        assert any("LLM key" in n for n in result["not_checked"])  # confirms this is the rules path, not the AI path
