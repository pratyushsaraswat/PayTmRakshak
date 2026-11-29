"""Fixed, hand-picked data for the one-click demo buttons ("instant example") on each of the
three home-screen features. These never call an LLM, so they work even if the AI key has no
credit, no quota, or no network — a real judge typing their own story/screenshot/message still
goes through the live agent as normal; only these canned buttons bypass it.

Kept in one place (rather than duplicated in api.py and scripts/seed_demo_case.py) so there's a
single source of truth for what the "instant" demo shows.
"""
from __future__ import annotations

FRAUD_DETAILS = {
    "victim_name": "Demo Victim",
    "victim_mobile": "9876543210",
    "victim_bank": "SBI Bank - 7886",
    "scam_type": "fake_cashback_or_prize",
    "authorised_by_victim": True,  # the victim themself paid, believing it was a real cashback offer
    "story_summary": (
        "I scanned a QR code from a message promising a cashback offer and paid Rs 10 to a UPI ID to 'claim' it. "
        "No cashback arrived, and I now believe the UPI ID belongs to a scammer, not a real merchant."
    ),
}

FRAUD_EVIDENCE = {
    "amount_inr": 10,
    "utr": "633033411045",
    "payee_vpa": "cashbackoffer@ybl",
    "timestamp_iso": "2026-11-26T18:21:00",
    "status": "success",
}

PAYMENT_ISSUE_DETAILS = {
    "victim_name": "Demo Victim",
    "victim_mobile": "9876543210",
    "victim_bank": "HDFC Bank",
    "story_summary": "I paid a shop; the app froze; I paid again and was debited twice.",
}

# Timestamps deliberately far enough in the past that the RBI TAT window (1 working day for
# debited_not_credited) has already passed, so the demo shows the compensation path immediately
# instead of "the bank still has time" -- without touching the global demo clock.
PAYMENT_ISSUE_EVIDENCE = [
    {"amount_inr": 1200, "utr": "512345678901", "payee_vpa": "medico@okaxis", "timestamp_iso": "2026-11-15T10:00:00", "status": "success"},
    {"amount_inr": 1200, "utr": "512345678902", "payee_vpa": "medico@okaxis", "timestamp_iso": "2026-11-15T10:01:00", "status": "failed"},
]

# This works through Rakshak Check's deterministic rule-based message scan alone (regex, no LLM
# needed) -- "asks to approve/scan/PIN to RECEIVE money" and "cashback" both trigger hard signals,
# so it reliably comes back red even with no AI key configured. An LLM key, if present, only adds
# to this; it never needs to replace it.
CHECK_EXAMPLE_MESSAGE = "Congratulations! You've won Rs 5000 cashback. Approve the request and enter your UPI PIN right now to receive it, offer expires today."
