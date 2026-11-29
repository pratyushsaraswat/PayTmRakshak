"""Evidence intake. The model reads; deterministic validators check; only the USER confirms."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Case, Evidence
from . import case_service, events, policy, registry, validators

STATUSES = {"success", "failed", "pending", "unknown"}
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


class EvidenceInvalid(Exception):
    def __init__(self, issues: list[validators.Issue]):
        self.issues = issues
        super().__init__("; ".join(f"{i.field}: {i.message}" for i in issues))


def _issue_dicts(items: list[validators.Issue]) -> list[dict]:
    return [asdict(i) for i in items]


def ingest_screenshot(db: Session, case: Case, extractor, image_bytes: bytes, media_type: str, filename: str | None) -> Evidence:
    result = extractor.extract(image_bytes, media_type)
    values = dict(result.get("values") or {})
    conf = dict(result.get("confidence") or {})
    min_conf = float(policy.get_policy(db, "approvals")["min_field_confidence"])
    cleaned = validators.clean_values(values)
    issues = validators.validate_values(db, cleaned).issues + validators.confidence_issues(conf, min_conf)
    if not result.get("is_payment_screenshot", True):
        issues.insert(0, validators.Issue("image", "invalid", "This does not look like a payment screenshot"))
    ev = Evidence(case_id=case.id, source="screenshot", filename=filename, extracted=values, confidence=conf, issues=_issue_dicts(issues))
    db.add(ev)
    db.flush()
    saved = None
    if media_type in EXT:
        path = get_settings().storage_dir / case.id / f"evidence-{ev.id}.{EXT[media_type]}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(image_bytes)
        saved = path.name
    events.append_event(db, case.id, "evidence_extracted", {
        "evidence_id": ev.id, "values": values, "confidence": conf, "issues": ev.issues, "file": saved,
    }, actor="agent")
    return ev


def confirm(db: Session, case: Case, ev: Evidence, values: dict | None = None, actor: str = "user") -> Evidence:
    """The user signs off on exact values (possibly corrected). Blocking validation issues stop it."""
    if ev.case_id != case.id:
        raise KeyError(ev.id)
    base = validators.clean_values(ev.extracted or {})
    merged = validators.clean_values({**base, **{k: v for k, v in (values or {}).items() if v is not None}})
    merged.setdefault("status", "unknown")
    problems = validators.validate_values(db, merged).blocking
    if merged.get("status") not in STATUSES:
        problems.append(validators.Issue("status", "invalid", f"status must be one of {sorted(STATUSES)}"))
    if problems:
        raise EvidenceInvalid(problems)
    edited = sorted(k for k in merged if k in validators.REQUIRED_FIELDS + ("status",) and merged.get(k) != base.get(k))
    ev.confirmed, ev.confirmed_values = True, merged
    events.append_event(db, case.id, "evidence_confirmed", {"evidence_id": ev.id, "values": merged, "edited_fields": edited}, actor=actor)
    _after_confirm(db, case, merged)
    return ev


def create_manual(db: Session, case: Case, values: dict) -> Evidence:
    """The user typed the values themselves, so typing is the confirmation."""
    ev = Evidence(case_id=case.id, source="manual", extracted=validators.clean_values(values), confidence={}, issues=[])
    db.add(ev)
    db.flush()
    events.append_event(db, case.id, "evidence_entered_manually", {"evidence_id": ev.id}, actor="user")
    return confirm(db, case, ev, None, actor="user")


def _after_confirm(db: Session, case: Case, values: dict) -> None:
    if case.state == "REPORTED":
        case_service.transition(db, case, "EVIDENCE_VERIFIED", "system", "user confirmed payment evidence")
    if case.case_type == "FRAUD":
        rep = registry.add_report(
            db, vpa=values["payee_vpa"], case_id=case.id, reporter_id=case.reporter_id, utr=values["utr"],
            amount_inr=float(values["amount_inr"]), scam_type=(case.data or {}).get("scam_type"),
        )
        events.append_event(db, case.id, "registry_report_added", {"vpa": rep.vpa, "distinct_reporters": rep.distinct_reporters, "status": rep.status}, actor="system")
