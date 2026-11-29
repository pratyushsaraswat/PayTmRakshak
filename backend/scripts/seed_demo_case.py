"""Seed one fully-worked fraud case for a live demo, with zero LLM dependency.

Same data as the "Try example" buttons wired into the UI (POST /demo/seed-fraud etc, see
app/core/demo_fixtures.py) -- use this CLI version only as a fallback if the server's own HTTP
layer is the thing that's broken.

Run this against the SAME database the backend server is using (it reads DATABASE_URL from
.env the same way the server does), then open it in the frontend without typing anything:

    python scripts/seed_demo_case.py

It prints the case id and a ready-to-paste browser console snippet that loads it straight
into the Tracker/Complaints/Evidence tabs.

Why no LLM call: the narrative text falls back to a deterministic template when no narrator
is given (see complaints.make_narrative), so this works even if your LLM key has no credits
or is rate-limited right before you go on stage.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters.sandbox import SandboxFraudNet
from app.config import get_settings
from app.core import case_service, demo_fixtures, evidence_service, tools
from app.db import create_all, make_engine, make_session_factory
from app.ports import Services

CASE = demo_fixtures.FRAUD_DETAILS
EVIDENCE = demo_fixtures.FRAUD_EVIDENCE


def main() -> None:
    st = get_settings()
    engine = make_engine(st.database_url)
    create_all(engine)
    session_factory = make_session_factory(engine)
    db = session_factory()
    try:
        case_service.bootstrap(db, st.policies_dir, st.data_dir)
        case = case_service.create_case(db, language="en", case_type="FRAUD", reporter_id="demo-judge")
        case_service.set_details(db, case, CASE, "agent")
        evidence_service.create_manual(db, case, EVIDENCE)  # auto-confirms -> EVIDENCE_VERIFIED

        services = Services(fraudnet=SandboxFraudNet())  # llm=None, narrator=None: template narrative, no API call
        ctx = tools.ToolContext(db=db, case=case, services=services, actor="demo-seed")
        hold = tools.execute(ctx, "request_hold", {})
        pack = tools.execute(ctx, "prepare_complaints", {})

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    print(f"\nSeeded case {case.id} (state={case.state})")
    print(f"  hold: {hold.get('status')} (reference={hold.get('reference')})")
    print(f"  complaints prepared: {pack.get('prepared')}")
    print("\nOpen it in the running frontend: paste this into the browser DevTools console, then reload.\n")
    print(f'  localStorage.setItem("rakshak.case", "{case.id}"); location.hash = "case"; location.reload();')


if __name__ == "__main__":
    main()
