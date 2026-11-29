"""Deterministic validation. The model reads; this code decides whether a value is acceptable."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..models import UpiHandle

UTR_RE = re.compile(r"^\d{12}$")
VPA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,255}@[A-Za-z][A-Za-z0-9.\-]{1,63}$")

REQUIRED_FIELDS = ("amount_inr", "utr", "payee_vpa", "timestamp_iso")


def normalise_vpa(vpa: str) -> str:
    return vpa.strip().lower()


def split_vpa(vpa: str) -> tuple[str, str]:
    local, _, handle = normalise_vpa(vpa).partition("@")
    return local, handle


def lookup_handle(db: Session, vpa: str) -> UpiHandle | None:
    _, handle = split_vpa(vpa)
    return db.get(UpiHandle, handle) if handle else None


def parse_timestamp(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:  # normalise to naive IST wall-clock
        parsed = parsed.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))).replace(tzinfo=None)
    return parsed


@dataclass
class Issue:
    field: str
    problem: str  # invalid | missing | low_confidence | unknown_handle
    message: str


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)

    @property
    def blocking(self) -> list[Issue]:
        return [i for i in self.issues if i.problem != "unknown_handle"]

    @property
    def ok(self) -> bool:
        return not self.blocking


def validate_values(db: Session, values: dict) -> ValidationResult:
    res = ValidationResult()
    for f in REQUIRED_FIELDS:
        if values.get(f) in (None, ""):
            res.issues.append(Issue(f, "missing", f"{f} is required"))
    if values.get("utr") not in (None, "") and not UTR_RE.match(str(values["utr"]).strip()):
        res.issues.append(Issue("utr", "invalid", "UTR must be exactly 12 digits"))
    vpa = values.get("payee_vpa")
    if vpa not in (None, ""):
        if not VPA_RE.match(str(vpa).strip()):
            res.issues.append(Issue("payee_vpa", "invalid", "UPI ID must look like name@handle"))
        elif lookup_handle(db, str(vpa)) is None:
            res.issues.append(Issue("payee_vpa", "unknown_handle", "Handle not in our NPCI-derived table (not necessarily wrong)"))
    amt = values.get("amount_inr")
    if amt not in (None, ""):
        try:
            if float(amt) <= 0:
                res.issues.append(Issue("amount_inr", "invalid", "Amount must be positive"))
        except (TypeError, ValueError):
            res.issues.append(Issue("amount_inr", "invalid", "Amount must be a number"))
    ts = values.get("timestamp_iso")
    if ts not in (None, ""):
        when = parse_timestamp(str(ts))
        if when is None:
            res.issues.append(Issue("timestamp_iso", "invalid", "Time must be an ISO date-time"))
        else:
            from .. import clock
            now_ist = clock.to_ist(clock.now_utc())
            if when > now_ist + dt.timedelta(hours=1):
                res.issues.append(Issue("timestamp_iso", "invalid", "This date is in the future. Please check the date and year."))
            elif when < now_ist - dt.timedelta(days=180):
                res.issues.append(Issue("timestamp_iso", "invalid", "This payment is more than 6 months old. Please check the year on the screenshot."))
    return res


def confidence_issues(confidence: dict, min_conf: float, fields: tuple[str, ...] = REQUIRED_FIELDS) -> list[Issue]:
    out = []
    for f in fields:
        c = confidence.get(f)
        if c is not None and float(c) < min_conf:
            out.append(Issue(f, "low_confidence", f"Model confidence {float(c):.2f} is below {min_conf:.2f}; please confirm"))
    return out


def clean_values(values: dict) -> dict:
    out = dict(values)
    if out.get("utr") is not None:
        out["utr"] = re.sub(r"\s+", "", str(out["utr"]))
    if out.get("payee_vpa") is not None:
        out["payee_vpa"] = normalise_vpa(str(out["payee_vpa"]))
    if out.get("amount_inr") not in (None, ""):
        try:
            out["amount_inr"] = round(float(str(out["amount_inr"]).replace(",", "")), 2)
        except ValueError:
            pass
    return out
