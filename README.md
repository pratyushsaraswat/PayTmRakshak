# Paytm Rakshak

An AI teammate that works a UPI victim's case end to end: it listens in Hindi or English, reads payment
screenshots, prepares the complaints, tracks the RBI deadlines and hands serious cases to a human.

It also covers **stuck / failed / double-debited payments**, and has **Rakshak Check**, a pre-payment risk check
backed by a **community warning registry** built only from verified reports.

## What is real and what is not

| Real (works on real inputs) | Sandbox / prepared only (needs Paytm or government access) |
|---|---|
| Screenshot reading (Claude vision) and deterministic validation | The account **hold** (recorded in our DB, labelled simulated, freezes nothing) |
| Complaint generation, with a grounding check against confirmed facts | **Filing** with the bank, 1930 / cybercrime.gov.in, NPCI (documents are *prepared*; the user files and records the reference) |
| RBI deadlines and compensation, computed from policy rows + India bank-day calendar | Paytm-internal signals (account age, internal complaint counts) |
| Guarded agent, hash-chained audit log, human approval and hand-off | Name on a UPI ID vs shop name (needs a bank/PSP verification API) |
| UPI handle lookup (NPCI-derived table), message scam rules + AI reading | |
| Live Google Safe Browsing and SerpApi checks, when keys are set | |

Nothing is mocked to look real. Any check that cannot run is reported as **not checked**.
The UI shows which providers are live on the home screen, and a **Sandbox** label on simulated steps.

## Run it

```bash
# backend
cd backend
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...        # needed for the agent and screenshot reading
uvicorn app.api:app --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                          # http://localhost:5173
```

Or `docker compose up` for Postgres + backend (copy `.env.example` to `.env` first).
Without `ANTHROPIC_API_KEY` the app still runs: evidence can be entered by hand, and Rakshak Check applies its
rules and says the AI reading was not performed.

Optional keys: `GOOGLE_SAFE_BROWSING_KEY`, `SERPAPI_KEY`. Set `ADMIN_TOKEN` to protect `/admin/*`.

## Tests

```bash
cd backend && python -m pytest -q     # 77 tests
cd frontend && npm run build          # type-checks and builds
```

The agent tests use a scripted model only to exercise the **guard** and the loop. They do not claim model quality;
that needs a real key.

## Design in one page

- **Ports and adapters** (`app/ports.py`, `app/adapters/`): the core never imports a vendor. Sandbox adapters
  simulate an action and say so.
- **Event-sourced case** (`core/events.py`): append-only, hash-chained; the case state is replayed from it.
- **State machines** (`core/states.py`): separate graphs for fraud and payment-issue cases; illegal jumps raise.
- **Tool guard** (`core/tools.py`): the model picks tools; code checks state, case type, policy and approvals.
  A refused call is logged and the model is told why. Evidence can only be confirmed by the user.
- **Policy as data** (`policies/*.yaml` -> `policies` table): every threshold and deadline has a source link.
- **Grounding check** (`core/complaints.py`): the model writes only one narrative paragraph; any number, UTR or
  UPI ID not in the confirmed facts makes it fall back to a template.
- **Registry** (`core/registry.py`): verified reports, one vote per reporter, threshold and decay; "confirmed" is set
  only by a named human reviewer. The word "convicted" is never used.
- **Human hand-off** (`core/handoff.py`): rules (high value, vulnerable user, missed deadline) trigger it; the brief
  contains everything so the victim never repeats the story.

## Demo script (3 minutes)

1. **Check:** paste a UPI ID and a fake cashback message -> red, with reasons and "not checked" items listed.
2. **Fraud case:** speak the story in Hindi, upload a real screenshot, fix a value, confirm.
3. Ask "freeze it now" before confirming -> the guard refuses (see the Audit tab, `tool_blocked`).
4. Hold recorded (sandbox badge), complaints prepared, the 1930 script, the tracker with RBI deadlines.
5. **Payment issue:** upload two screenshots (double debit) -> duplicate found, wait advice; Admin -> demo clock +10 days
   -> the agent prepares the ticket with compensation computed from the policy.
6. **Registry:** have 3 different people report the same real scam UPI ID through the app; watch the check change.

## Before you rely on it (open items)

- **RBI "T+n days":** confirm whether days are working or calendar days in the circular, then edit
  `policies/rbi.yaml` (`day_counting`). No code change needed.
- **Ombudsman wait (30 days)** is from RB-IOS 2021; RB-IOS 2026 took effect on 1 July 2026. Re-check.
- **UPI handle table** (`backend/data/upi_handles.csv`): rows marked "verify" come from third-party lists citing NPCI.
  Refresh from https://npci.org.in/what-we-do/upi/3rd-party-apps.
- **Thresholds** in `policies/process.yaml` are team choices, not regulation.
- **Prototype limits:** no user login (the reporter id is a browser-generated id), admin protected only by an optional
  token, no rate limiting. A production registry needs authentication, abuse controls and a legal review.
- Live Claude behaviour was verified for request/response shape only (fake transport), not with a real key.
