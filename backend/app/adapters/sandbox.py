"""Sandbox adapters. They SIMULATE an external action and say so. They never invent facts."""
from __future__ import annotations

from ..ports import HoldReceipt


class SandboxFraudNet:
    """Stands in for Paytm / I4C (CFCFRMS) hold requests, which need access we do not have."""

    def request_hold(self, *, case_id: str, utr: str, payee_vpa: str, amount_inr: float) -> HoldReceipt:
        return HoldReceipt(
            reference=f"RKS-HOLD-{case_id[:6].upper()}",
            simulated=True,
            message="Recorded in the Rakshak sandbox. This does NOT freeze any account; it needs Paytm / I4C access to take effect.",
        )
