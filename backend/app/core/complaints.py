"""Complaint pack generation.

Deterministic templates fill every number and ID. The model may write only the short narrative paragraph, and a
grounding check rejects it if it contains any number, UTR or UPI ID that is not in the confirmed facts.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import jinja2
from sqlalchemy.orm import Session
from xml.sax.saxutils import escape

from .. import clock
from ..config import get_settings
from ..models import Case, Complaint
from . import deadlines, events, facts as facts_mod, policy
from .facts import ComplaintFacts

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

SCAM_LABELS = {
    "collect_request_approved": "UPI collect/payment-request fraud (victim was asked to approve a request)",
    "fake_cashback_or_prize": "Fake cashback, prize or lottery fraud",
    "fake_kyc_or_authority": "Impersonation fraud (fake KYC / bank / authority)",
    "remote_access_app": "Remote-access app fraud",
    "fake_merchant_or_qr": "Fake merchant or tampered QR code",
    "wrong_or_unknown_transfer": "Payment to a wrong or unknown account",
    "other": "Other online financial fraud",
}


def _inr(v: float) -> str:
    return f"₹{v:,.2f}"


def _dtfmt(v: dt.datetime) -> str:
    return v.strftime("%d %b %Y, %I:%M %p")


def _dfmt(v: dt.date) -> str:
    return v.strftime("%d %b %Y")


_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)), undefined=jinja2.StrictUndefined,
    trim_blocks=True, lstrip_blocks=True, autoescape=False, keep_trailing_newline=True,
)
_env.filters.update(inr=_inr, dtfmt=_dtfmt, dfmt=_dfmt)


# ---------------------------------------------------------------- grounding
_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_VPA_RE = re.compile(r"[A-Za-z0-9._\-]+@[A-Za-z][A-Za-z0-9.\-]*")


def _norm_num(tok: str) -> str:
    return tok.replace(",", "").rstrip(".")


def _date_tokens(d: dt.date | dt.datetime | None) -> set[str]:
    if d is None:
        return set()
    out = {str(d.day), f"{d.day:02d}", str(d.month), f"{d.month:02d}", str(d.year), f"{d.year % 100:02d}"}
    if isinstance(d, dt.datetime):
        h12 = d.hour % 12 or 12
        out |= {str(d.hour), f"{d.hour:02d}", str(h12), f"{h12:02d}", str(d.minute), f"{d.minute:02d}"}
    return out


def allowed_tokens(f: ComplaintFacts) -> tuple[set[str], set[str]]:
    nums = {_norm_num(x) for x in (
        f"{f.amount_inr:.2f}", f"{f.amount_inr:,.2f}", f"{f.amount_inr:.0f}", f"{f.amount_inr:,.0f}", f.utr, f.victim_mobile,
        str(f.days_late), f"{f.compensation_inr:.0f}", f"{f.compensation_inr:.2f}",
    )}
    if f.other_utr:
        nums.add(f.other_utr)
    nums |= _date_tokens(f.txn_time) | _date_tokens(f.due_on)
    nums |= {_norm_num(t) for t in _NUM_RE.findall(f.story_summary)}  # numbers the victim themselves stated
    vpas = {f.payee_vpa.lower()}
    if f.victim_upi_id:
        vpas.add(f.victim_upi_id.lower())
    vpas |= {v.lower() for v in _VPA_RE.findall(f.story_summary)}
    return nums, vpas


def ungrounded_tokens(text: str, f: ComplaintFacts) -> list[str]:
    nums, vpas = allowed_tokens(f)
    bad = [m.lower() for m in _VPA_RE.findall(text) if m.lower() not in vpas]
    text_wo_vpa = _VPA_RE.sub(" ", text)
    bad += [t for t in _NUM_RE.findall(text_wo_vpa) if _norm_num(t) not in nums]
    return bad


def fallback_narrative(f: ComplaintFacts) -> str:
    when = f"{_dtfmt(f.txn_time)}"
    if f.case_type == "FRAUD":
        label = SCAM_LABELS.get(f.scam_type or "other", SCAM_LABELS["other"])
        base = f"On {when} I paid {_inr(f.amount_inr)} by UPI (UTR {f.utr}) to {f.payee_vpa}. I believe I was the victim of: {label.lower()}."
    else:
        base = (
            f"On {when} my account was debited {_inr(f.amount_inr)} for a UPI payment to {f.payee_vpa} (UTR {f.utr}) "
            f"that did not complete correctly."
        )
        if f.other_utr:
            base += f" A separate payment of the same amount to the same payee (UTR {f.other_utr}) also went through."
    return f"{base} In my own words: {f.story_summary.strip()}"


def make_narrative(f: ComplaintFacts, narrator) -> tuple[str, str]:
    """Returns (text, source) where source is 'llm' or 'template'."""
    if narrator is not None:
        for _ in range(2):
            try:
                text = (narrator.narrate(f.model_dump(mode="json")) or "").strip()
            except Exception:  # network / API failure: fall back, never block the victim
                break
            if text and not ungrounded_tokens(text, f):
                return text, "llm"
    return fallback_narrative(f), "template"


# ---------------------------------------------------------------- rendering
def _context(db: Session, f: ComplaintFacts, narrative: str, now_ist: dt.datetime, extra: dict | None = None) -> dict:
    unauth = policy.get_policy(db, "rbi_unauthorised_txn")
    process = policy.get_policy(db, "fraud_process")
    zl = int(unauth["zero_liability_report_within_working_days"])
    within = now_ist.date() <= deadlines.add_days(f.txn_time.date(), zl, "working")
    ctx = dict(
        f=f, narrative=narrative, reported_on=now_ist, within_zero_liability=within, zero_liability_days=zl,
        reversal_days=int(unauth["shadow_reversal_within_working_days"]), unauth_source=policy.get_policy_source(db, "rbi_unauthorised_txn"),
        tat_source=policy.get_policy_source(db, "rbi_tat_upi"), process=process, per_day=f.per_day_inr,
        scam_label=SCAM_LABELS.get(f.scam_type or "other", SCAM_LABELS["other"]), cyber_ref=None, app_reference=None,
    )
    ctx.update(extra or {})
    return ctx


def render(template: str, ctx: dict) -> str:
    return _env.get_template(template).render(**ctx).strip() + "\n"


def pack_templates(case_type: str, language: str) -> list[tuple[str, str]]:
    summary = ("victim_summary", f"victim_summary.{'hi' if language == 'hi' else 'en'}.j2")
    if case_type == "FRAUD":
        return [("bank", "bank_dispute.en.j2"), ("cyber_1930", "cyber_1930.en.j2"), ("npci", "npci_dispute.en.j2"), summary]
    return [("paytm_ticket", "paytm_ticket.en.j2"), summary]


def write_pdf(text: str, path: Path, title: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    path.parent.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    story = [Paragraph(escape(title), styles["Title"]), Spacer(1, 6 * mm)]
    for line in text.replace("₹", "Rs. ").splitlines():
        story.append(Paragraph(escape(line) if line.strip() else "&nbsp;", body))
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm, title=title).build(story)


@dataclass
class PackResult:
    complaints: list[Complaint]
    narrative_source: str


def generate_pack(db: Session, case: Case, narrator, *, extra: dict | None = None) -> PackResult:
    """Builds facts (raises MissingFacts), renders every document, stores rows + PDFs, logs events."""
    f = facts_mod.build_facts(db, case)
    narrative, source = make_narrative(f, narrator)
    now_ist = clock.to_ist(clock.now_utc())
    ctx = _context(db, f, narrative, now_ist, extra)
    out_dir = get_settings().storage_dir / case.id
    created: list[Complaint] = []
    for channel, template in pack_templates(case.case_type, case.language):
        text = render(template, ctx)
        row = Complaint(case_id=case.id, channel=channel, text=text, narrative_source=source)
        if channel != "victim_summary" or not template.endswith(".hi.j2"):
            pdf = out_dir / f"{channel}.pdf"
            write_pdf(text, pdf, f"{channel.replace('_', ' ').title()} - case {case.id}")
            row.pdf_path = str(pdf)
        db.add(row)
        db.flush()
        events.append_event(db, case.id, "complaint_prepared", {
            "channel": channel, "complaint_id": row.id, "narrative_source": source,
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
        }, actor="agent")
        created.append(row)
    return PackResult(created, source)


def render_escalation(db: Session, case: Case, narrator, template: str = "npci_dispute.en.j2", extra: dict | None = None) -> str:
    f = facts_mod.build_facts(db, case)
    narrative, _ = make_narrative(f, narrator)
    return render(template, _context(db, f, narrative, clock.to_ist(clock.now_utc()), extra))
