"""Stuck / failed / double-debit logic. All numbers (TAT days, compensation) come from the policy table."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import deadlines


@dataclass
class Txn:
    evidence_id: str
    utr: str
    payee_vpa: str
    amount_inr: float
    time: dt.datetime  # naive IST wall-clock
    status: str = "unknown"  # success | failed | pending | unknown


@dataclass
class DuplicateGroup:
    payee_vpa: str
    amount_inr: float
    txns: list[Txn] = field(default_factory=list)

    @property
    def disputed(self) -> Txn:
        """The debit to dispute: prefer a failed/pending one, otherwise the later of the two."""
        for st in ("failed", "pending"):
            for t in sorted(self.txns, key=lambda x: x.time, reverse=True):
                if t.status == st:
                    return t
        return sorted(self.txns, key=lambda x: x.time)[-1]

    @property
    def kept(self) -> Txn:
        return next(t for t in sorted(self.txns, key=lambda x: x.time) if t is not self.disputed)


def find_duplicates(txns: list[Txn], window_minutes: int) -> list[DuplicateGroup]:
    """Same payee, same amount, different UTR, within the window."""
    groups: list[DuplicateGroup] = []
    used: set[str] = set()
    ordered = sorted(txns, key=lambda t: t.time)
    for i, a in enumerate(ordered):
        if a.evidence_id in used:
            continue
        members = [a]
        for b in ordered[i + 1:]:
            if (
                b.evidence_id not in used
                and b.utr != a.utr
                and b.payee_vpa == a.payee_vpa
                and abs(b.amount_inr - a.amount_inr) < 0.005
                and abs((b.time - a.time).total_seconds()) <= window_minutes * 60
            ):
                members.append(b)
        if len(members) > 1:
            for m in members:
                used.add(m.evidence_id)
            groups.append(DuplicateGroup(a.payee_vpa, a.amount_inr, members))
    return groups


@dataclass
class TatResult:
    scenario: str
    label: str
    txn_date: dt.date
    tat_days: int
    due_on: dt.date
    days_late: int
    compensation_inr: float
    within_window: bool
    day_counting: str


def evaluate_tat(tat_policy: dict, scenario: str, txn_time: dt.datetime, as_of: dt.date) -> TatResult:
    sc = tat_policy["scenarios"][scenario]
    mode = tat_policy.get("day_counting", "working")
    txn_date = txn_time.date()
    due = deadlines.add_days(txn_date, int(sc["tat_days"]), mode)
    late = deadlines.days_between(due, as_of, mode)
    return TatResult(
        scenario=scenario,
        label=sc["label"],
        txn_date=txn_date,
        tat_days=int(sc["tat_days"]),
        due_on=due,
        days_late=late,
        compensation_inr=float(sc["compensation_per_day_inr"]) * late,
        within_window=as_of <= due or late == 0,
        day_counting=mode,
    )
