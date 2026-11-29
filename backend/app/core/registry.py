"""Community warning registry for UPI IDs.

Rules: only verified reports count; one vote per reporter per UPI ID; a public warning needs several
distinct reporters inside a time window; 'confirmed' is set only by a named human reviewer. The word
'convicted' is never used: only a court can convict.
"""
from __future__ import annotations

import datetime as dt
import hashlib

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import clock
from ..config import get_settings
from ..models import UpiReport, VpaReputation
from . import policy, validators


def hash_reporter(reporter_id: str) -> str:
    salt = get_settings().reporter_hash_salt
    return hashlib.sha256(f"{salt}:{reporter_id}".encode()).hexdigest()


def add_report(db: Session, *, vpa: str, case_id: str, reporter_id: str, utr: str, amount_inr: float, scam_type: str | None) -> VpaReputation:
    vpa = validators.normalise_vpa(vpa)
    rh = hash_reporter(reporter_id)
    existing = db.execute(select(UpiReport).where(UpiReport.vpa == vpa, UpiReport.reporter_hash == rh)).scalar_one_or_none()
    if existing is None:
        db.add(UpiReport(vpa=vpa, case_id=case_id, reporter_hash=rh, utr=utr, amount_inr=amount_inr, scam_type=scam_type))
        db.flush()
    return recompute(db, vpa)


def recompute(db: Session, vpa: str) -> VpaReputation:
    cfg = policy.get_policy(db, "registry")
    cutoff = clock.now_utc() - dt.timedelta(days=int(cfg["window_days"]))
    rows = list(db.execute(select(UpiReport).where(UpiReport.vpa == vpa, UpiReport.created_at >= cutoff)).scalars())
    rep = db.get(VpaReputation, vpa)
    if rep is None:
        rep = VpaReputation(vpa=vpa)
        db.add(rep)
    rep.distinct_reporters = len({r.reporter_hash for r in rows})
    rep.total_amount_inr = float(sum(r.amount_inr for r in rows))
    rep.first_reported_at = min((r.created_at for r in rows), default=None)
    rep.last_reported_at = max((r.created_at for r in rows), default=None)
    if rep.status not in ("under_review", "confirmed"):  # human decisions are never overwritten by the counter
        rep.status = "reported" if rep.distinct_reporters >= int(cfg["min_distinct_reporters_for_warning"]) else "none"
    db.flush()
    return rep


def review(db: Session, vpa: str, reviewer: str, decision: str, note: str | None = None) -> VpaReputation:
    if decision not in ("under_review", "confirmed", "dismissed"):
        raise ValueError("decision must be under_review, confirmed or dismissed")
    if not reviewer.strip():
        raise ValueError("a named reviewer is required")
    vpa = validators.normalise_vpa(vpa)
    rep = db.get(VpaReputation, vpa) or recompute(db, vpa)
    if decision == "dismissed":
        rep.status = "none"
    else:
        rep.status = decision
    rep.reviewed_by, rep.reviewed_at, rep.review_note = reviewer, clock.now_utc(), note
    db.flush()
    return rep


def public_view(db: Session, vpa: str) -> dict:
    """What a person checking this UPI ID may see. Never exposes reporters."""
    vpa = validators.normalise_vpa(vpa)
    rep = recompute(db, vpa) if db.get(VpaReputation, vpa) else None
    cfg = policy.get_policy(db, "registry")
    if rep is None or rep.status == "none":
        return {"vpa": vpa, "status": "none", "reporters": None, "window_days": cfg["window_days"]}
    labels = {
        "reported": "Reported by {n} users (verified evidence)",
        "under_review": "Reported by {n} users, under review",
        "confirmed": "Confirmed fraud by a reviewer",
    }
    return {
        "vpa": vpa,
        "status": rep.status,
        "reporters": rep.distinct_reporters,
        "total_reported_inr": round(rep.total_amount_inr, 2),
        "window_days": cfg["window_days"],
        "label": labels[rep.status].format(n=rep.distinct_reporters),
        "reviewed_by": rep.reviewed_by if rep.status == "confirmed" else None,
    }


def counts(db: Session) -> dict:
    return {
        "reports": db.execute(select(func.count(UpiReport.id))).scalar_one(),
        "vpas": db.execute(select(func.count(VpaReputation.vpa))).scalar_one(),
    }
