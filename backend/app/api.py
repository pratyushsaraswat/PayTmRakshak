"""HTTP API. Thin: every rule lives in app.core."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock
from .config import get_settings
from .core import agent, case_service, demo_fixtures, events, evidence_service, handoff, registry, scheduler, states, tools, trust, validators
from .db import create_all, make_engine, make_session_factory
from .logging_conf import configure_logging, get_logger
from .models import Approval, Case, Complaint, Deadline, Evidence
from .ports import Services
from .services import build_services

configure_logging()
log = get_logger("api")

MAX_UPLOAD = 8 * 1024 * 1024


# ---------------------------------------------------------------- request bodies
class NewCase(BaseModel):
    language: str = "en"
    case_type: str = "FRAUD"
    reporter_id: Optional[str] = Field(default=None, max_length=64)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class ManualEvidence(BaseModel):
    amount_inr: float
    utr: str
    payee_vpa: str
    timestamp_iso: str
    status: str = "unknown"


class ConfirmIn(BaseModel):
    values: dict = Field(default_factory=dict)


class DecideIn(BaseModel):
    approve: bool
    approver: str


class FiledIn(BaseModel):
    reference: str = Field(min_length=3, max_length=64)


class EscalateIn(BaseModel):
    reason: str = "User asked for a person"


class CheckIn(BaseModel):
    upi_id: Optional[str] = None
    message: Optional[str] = Field(default=None, max_length=4000)
    shop_name: Optional[str] = Field(default=None, max_length=120)
    location_hint: Optional[str] = Field(default=None, max_length=120)


class ReviewIn(BaseModel):
    reviewer: str
    decision: str
    note: Optional[str] = None


class ClockIn(BaseModel):
    days: int = 0
    hours: int = 0


class ResolveHandoffIn(BaseModel):
    resolver: str
    note: Optional[str] = None


class MarkResolvedIn(BaseModel):
    note: Optional[str] = None


# ---------------------------------------------------------------- views
def ist_iso(d) -> str | None:
    return clock.to_ist(d).isoformat() if d else None


def case_view(db: Session, case: Case) -> dict:
    ev = list(db.execute(select(Evidence).where(Evidence.case_id == case.id).order_by(Evidence.created_at, Evidence.id)).scalars())
    comps = list(db.execute(select(Complaint).where(Complaint.case_id == case.id).order_by(Complaint.id)).scalars())
    dls = list(db.execute(select(Deadline).where(Deadline.case_id == case.id).order_by(Deadline.due_at)).scalars())
    aps = list(db.execute(select(Approval).where(Approval.case_id == case.id).order_by(Approval.id)).scalars())
    evts = events.list_events(db, case.id)
    hold = next((e.payload for e in reversed(evts) if e.type == "hold_requested"), None)
    brief = next((e.payload for e in reversed(evts) if e.type == "handoff_created"), None)
    chain_ok, _ = events.verify_chain(db, case.id)
    first = evts[0].ts if evts else case.created_at
    hold_ts = next((e.ts for e in evts if e.type == "hold_requested"), None)
    packed_ts = next((e.ts for e in evts if e.type == "complaint_prepared"), None)
    return {
        "id": case.id, "case_type": case.case_type, "state": case.state, "language": case.language,
        "created_at": ist_iso(case.created_at), "data": case.data or {},
        "allowed_next": sorted(s.value for s in states.allowed_next(case.case_type, case.state)),
        "missing": tools.missing_details(db, case), "escalation_triggers": handoff.escalation_reasons(db, case),
        "messages": [{"role": m.role, "text": m.content, "ts": ist_iso(m.ts)} for m in case_service.get_messages(db, case.id)],
        "evidence": [{
            "id": e.id, "source": e.source, "extracted": e.extracted, "confidence": e.confidence, "issues": e.issues,
            "confirmed": e.confirmed, "confirmed_values": e.confirmed_values, "has_image": e.source == "screenshot",
        } for e in ev],
        "complaints": [{
            "id": c.id, "channel": c.channel, "text": c.text, "status": c.status, "user_reference": c.user_reference,
            "narrative_source": c.narrative_source, "has_pdf": bool(c.pdf_path),
        } for c in comps],
        "deadlines": [{"id": d.id, "kind": d.kind, "due_at": ist_iso(d.due_at), "status": d.status, "note": d.note, "source_url": d.source_url} for d in dls],
        "approvals": [{"id": a.id, "action": a.action, "status": a.status, "reason": a.reason, "approver": a.approver} for a in aps],
        "hold": hold, "handoff": brief, "audit_chain_ok": chain_ok,
        "timers": {  # seconds from first message; backs the "time to complaints ready" claim with real timestamps
            "to_hold": int((hold_ts - first).total_seconds()) if hold_ts else None,
            "to_complaints": int((packed_ts - first).total_seconds()) if packed_ts else None,
        },
        "demo_clock_offset_hours": round(clock.offset().total_seconds() / 3600, 1),
    }


# ---------------------------------------------------------------- app factory
def create_app(session_factory=None, services: Services | None = None, start_scheduler: bool = True) -> FastAPI:
    st = get_settings()
    engine = None
    if session_factory is None:
        engine = make_engine(st.database_url)
        create_all(engine)
        session_factory = make_session_factory(engine)
    svc = services if services is not None else build_services(st)
    sched = {"obj": None}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with session_factory() as s:
            case_service.bootstrap(s, st.policies_dir, st.data_dir)
        if start_scheduler:
            from apscheduler.schedulers.background import BackgroundScheduler

            def tick():
                with session_factory() as s:
                    try:
                        scheduler.process_due_deadlines(s)
                        s.commit()
                    except Exception:  # noqa: BLE001
                        s.rollback()

            sched["obj"] = BackgroundScheduler()
            sched["obj"].add_job(tick, "interval", seconds=60, id="deadlines")
            sched["obj"].start()
        yield
        if sched["obj"]:
            sched["obj"].shutdown(wait=False)

    app = FastAPI(title="Paytm Rakshak", version="1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=st.cors_origins, allow_methods=["*"], allow_headers=["*"])
    app.state.session_factory, app.state.services = session_factory, svc

    def get_db():
        db = session_factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def admin(x_admin_token: str | None = Header(default=None)):
        required = os.getenv("ADMIN_TOKEN")
        if required and x_admin_token != required:
            raise HTTPException(401, "admin token required")

    def load_case(db: Session, case_id: str) -> Case:
        try:
            return case_service.get_case(db, case_id)
        except KeyError:
            raise HTTPException(404, "case not found")

    def need_ai(feature: str):
        if svc.llm is None:
            raise HTTPException(503, f"{feature} needs an LLM key on the server (ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY). You can still enter payment details by hand.")

    # ------------------------------------------------------------ meta
    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/config/public")
    def public_config():
        return {"live": svc.live, "sandbox_notice": "Account holds and filing with authorities are simulated or prepared only; they need Paytm / I4C access.",
                "demo_clock_offset_hours": round(clock.offset().total_seconds() / 3600, 1)}

    # ------------------------------------------------------------ cases
    @app.post("/cases")
    def new_case(body: NewCase, db: Session = Depends(get_db)):
        try:
            case = case_service.create_case(db, language=body.language, case_type=body.case_type, reporter_id=body.reporter_id or "anon-" + os.urandom(6).hex())
        except ValueError:
            raise HTTPException(422, "case_type must be FRAUD or PAYMENT_ISSUE")
        log.info("case=%s created (type=%s, language=%s)", case.id, case.case_type, case.language)
        return case_view(db, case)

    @app.get("/cases/{case_id}")
    def get_case(case_id: str, db: Session = Depends(get_db)):
        return case_view(db, load_case(db, case_id))

    @app.post("/cases/{case_id}/messages")
    def post_message(case_id: str, body: MessageIn, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        need_ai("The AI agent")
        if case.state in ("RESOLVED", "ESCALATED"):
            raise HTTPException(409, f"case is {case.state}")
        log.info("case=%s POST /messages: %r", case.id, body.text[:200])
        case_service.add_message(db, case.id, "user", body.text)
        try:
            reply = agent.run_agent(db, case, svc)
        except agent.AgentUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001  LLM overload / bad tool args must not look like 'server down'
            log.exception("case=%s agent failed", case.id)
            db.rollback()
            raise HTTPException(503, f"The AI assistant is busy right now ({type(exc).__name__}). Please press Send again in a few seconds.")
        log.info("case=%s reply: %r", case.id, reply.text[:200])
        return {"reply": reply.text, "tool_events": reply.tool_events, "case": case_view(db, case)}

    # ------------------------------------------------------------ evidence
    @app.post("/cases/{case_id}/evidence")
    async def upload_evidence(case_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        if svc.extractor is None:
            raise HTTPException(503, "Screenshot reading needs an LLM key on the server (ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY). Use manual entry instead.")
        if file.content_type not in evidence_service.EXT:
            raise HTTPException(415, "Upload a PNG, JPEG, WEBP or GIF screenshot")
        data = await file.read()
        if not data or len(data) > MAX_UPLOAD:
            raise HTTPException(413, "File is empty or larger than 8 MB")
        log.info("case=%s POST /evidence: %s (%d bytes, %s)", case.id, file.filename, len(data), file.content_type)
        try:
            ev = evidence_service.ingest_screenshot(db, case, svc.extractor, data, file.content_type, file.filename)
        except Exception as exc:  # noqa: BLE001
            log.exception("case=%s screenshot read failed", case.id)
            raise HTTPException(502, f"Could not read the screenshot ({type(exc).__name__}). Please try again or enter the details by hand.")
        log.info("case=%s evidence=%s extracted, issues=%s", case.id, ev.id, ev.issues)
        return {"evidence_id": ev.id, "issues": ev.issues, "case": case_view(db, case)}

    # ------------------------------------------------------------ demo autopilot
    DEMO_DEFAULTS = {
        "victim_name": "Demo Victim", "victim_mobile": "9876543210",
        "scam_type": "fake_cashback_or_prize", "authorised_by_victim": True,
        "story_summary": "I scanned a QR code / paid a UPI ID from a message promising a cashback offer; no cashback arrived.",
    }

    @app.post("/cases/{case_id}/demo-autorun")
    async def demo_autorun(case_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
        """DEMO ONLY: one upload reads the screenshot with real AI, then auto-fills any missing victim
        details, auto-confirms the extraction, requests the hold and prepares complaints -- with no
        further taps. In the real product the user must tap to confirm extracted evidence themselves;
        this shortcut exists only to make a fast, repeatable live demo, and says so in its response."""
        case = load_case(db, case_id)
        if case.case_type != "FRAUD":
            raise HTTPException(400, "The demo autopilot is wired up for FRAUD cases only.")
        if svc.extractor is None:
            raise HTTPException(503, "Screenshot reading needs an LLM key on the server (ANTHROPIC_API_KEY, OPENAI_API_KEY, or GEMINI_API_KEY).")
        if file.content_type not in evidence_service.EXT:
            raise HTTPException(415, "Upload a PNG, JPEG, WEBP or GIF screenshot")
        data = await file.read()
        if not data or len(data) > MAX_UPLOAD:
            raise HTTPException(413, "File is empty or larger than 8 MB")
        log.info("case=%s POST /demo-autorun: %s (%d bytes, %s)", case.id, file.filename, len(data), file.content_type)

        try:
            ev = evidence_service.ingest_screenshot(db, case, svc.extractor, data, file.content_type, file.filename)
        except Exception as exc:  # noqa: BLE001
            log.exception("case=%s screenshot read failed", case.id)
            raise HTTPException(502, f"Could not read the screenshot ({type(exc).__name__}). Please try again or enter the details by hand.")
        log.info("case=%s evidence=%s extracted, issues=%s", case.id, ev.id, ev.issues)

        missing_defaults = {k: v for k, v in DEMO_DEFAULTS.items() if not (case.data or {}).get(k)}
        if missing_defaults:
            case_service.set_details(db, case, missing_defaults, "demo-autorun")
            log.info("case=%s demo-autorun auto-filled: %s", case.id, sorted(missing_defaults))

        try:
            evidence_service.confirm(db, case, ev, None, actor="demo-autorun")
        except evidence_service.EvidenceInvalid as exc:
            log.warning("case=%s demo-autorun could not auto-confirm: %s", case.id, exc.issues)
            raise HTTPException(422, {
                "stage": "confirm", "issues": [i.__dict__ for i in exc.issues],
                "hint": "The screenshot didn't show every required field clearly enough (amount, UTR, UPI ID, time). "
                        "Use the Evidence tab to confirm or correct the values by hand, then continue the chat.",
                "case": case_view(db, case),
            })
        log.info("case=%s demo-autorun auto-confirmed evidence=%s", case.id, ev.id)

        ctx = tools.ToolContext(db=db, case=case, services=svc, actor="demo-autorun")
        hold = tools.execute(ctx, "request_hold", {})
        pack = tools.execute(ctx, "prepare_complaints", {})
        log.info("case=%s demo-autorun done: hold=%s complaints=%s", case.id, hold.get("status"), pack.get("prepared"))

        return {
            "note": "DEMO SHORTCUT: evidence was auto-confirmed and the hold/complaints ran without a human tap. "
                    "In production, the user must confirm extracted evidence themselves before anything proceeds.",
            "evidence_id": ev.id, "hold": hold, "complaints": pack, "case": case_view(db, case),
        }

    @app.post("/demo/seed-fraud")
    def seed_demo_fraud(db: Session = Depends(get_db)):
        """INSTANT EXAMPLE, zero LLM calls: fixed victim details + a fixed confirmed payment, so this
        works even with no AI key, no credit, or no network. Typing your own story / uploading your
        own screenshot on the real Fraud flow still goes through the live agent as normal."""
        case = case_service.create_case(db, language="en", case_type="FRAUD", reporter_id="demo-judge-" + os.urandom(6).hex())
        case_service.set_details(db, case, demo_fixtures.FRAUD_DETAILS, "demo-seed")
        evidence_service.create_manual(db, case, demo_fixtures.FRAUD_EVIDENCE)  # auto-confirms -> EVIDENCE_VERIFIED
        ctx = tools.ToolContext(db=db, case=case, services=svc, actor="demo-seed")
        hold = tools.execute(ctx, "request_hold", {})
        pack = tools.execute(ctx, "prepare_complaints", {})
        log.info("case=%s seed-fraud done: hold=%s complaints=%s", case.id, hold.get("status"), pack.get("prepared"))
        return {
            "note": "INSTANT EXAMPLE: fixed demo data, no AI call was made. Start a real case from Home to use your own story/screenshot.",
            "hold": hold, "complaints": pack, "case": case_view(db, case),
        }

    @app.post("/demo/seed-payment-issue")
    def seed_demo_payment_issue(db: Session = Depends(get_db)):
        """INSTANT EXAMPLE, zero LLM calls: a fixed duplicate-debit pair dated far enough in the past
        that the RBI refund window has already elapsed, so the compensation path shows immediately."""
        case = case_service.create_case(db, language="en", case_type="PAYMENT_ISSUE", reporter_id="demo-judge-" + os.urandom(6).hex())
        case_service.set_details(db, case, demo_fixtures.PAYMENT_ISSUE_DETAILS, "demo-seed")
        for ev in demo_fixtures.PAYMENT_ISSUE_EVIDENCE:
            evidence_service.create_manual(db, case, ev)  # auto-confirms; 2nd call transitions -> EVIDENCE_VERIFIED
        ctx = tools.ToolContext(db=db, case=case, services=svc, actor="demo-seed")
        tat = tools.execute(ctx, "check_payment_issue", {})
        pack = tools.execute(ctx, "prepare_complaints", {})
        log.info("case=%s seed-payment-issue done: within_window=%s complaints=%s", case.id, tat.get("within_window"), pack.get("prepared"))
        return {
            "note": "INSTANT EXAMPLE: fixed demo data, no AI call was made. Start a real case from Home to use your own screenshots.",
            "tat": tat, "complaints": pack, "case": case_view(db, case),
        }

    @app.get("/demo/check-example")
    def demo_check_example():
        """The message below is caught by Rakshak Check's deterministic regex rules alone (no AI
        needed): it asks the user to approve/PIN to RECEIVE money and promises cashback. An AI key,
        if configured, only adds to this reading; it is never required for this example to work."""
        return {"message": demo_fixtures.CHECK_EXAMPLE_MESSAGE}

    @app.get("/cases/{case_id}/evidence/{evidence_id}/image")
    def evidence_image(case_id: str, evidence_id: str, db: Session = Depends(get_db)):
        load_case(db, case_id)
        folder = get_settings().storage_dir / case_id
        for p in folder.glob(f"evidence-{evidence_id}.*"):
            return FileResponse(p)
        raise HTTPException(404, "image not found")

    @app.post("/cases/{case_id}/evidence/manual")
    def manual_evidence(case_id: str, body: ManualEvidence, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        try:
            ev = evidence_service.create_manual(db, case, body.model_dump())
        except evidence_service.EvidenceInvalid as exc:
            db.rollback()
            raise HTTPException(422, {"issues": [i.__dict__ for i in exc.issues]})
        return {"evidence_id": ev.id, "case": case_view(db, case)}

    @app.post("/cases/{case_id}/evidence/{evidence_id}/confirm")
    def confirm_evidence(case_id: str, evidence_id: str, body: ConfirmIn, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        ev = db.get(Evidence, evidence_id)
        if ev is None or ev.case_id != case.id:
            raise HTTPException(404, "evidence not found")
        try:
            evidence_service.confirm(db, case, ev, body.values)
        except evidence_service.EvidenceInvalid as exc:
            raise HTTPException(422, {"issues": [i.__dict__ for i in exc.issues]})
        log.info("case=%s evidence=%s confirmed -> state=%s", case.id, evidence_id, case.state)
        return case_view(db, case)

    # ------------------------------------------------------------ approvals, complaints
    @app.post("/cases/{case_id}/approvals/{approval_id}/decide")
    def decide(case_id: str, approval_id: int, body: DecideIn, db: Session = Depends(get_db), _: None = Depends(admin)):
        case = load_case(db, case_id)
        ap = db.get(Approval, approval_id)
        if ap is None:
            raise HTTPException(404, "approval not found")
        try:
            out = tools.decide_approval(db, case, ap, body.approve, body.approver, svc)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"result": out, "case": case_view(db, case)}

    def load_complaint(db: Session, case: Case, cid: int) -> Complaint:
        c = db.get(Complaint, cid)
        if c is None or c.case_id != case.id:
            raise HTTPException(404, "complaint not found")
        return c

    @app.post("/cases/{case_id}/complaints/{cid}/approve")
    def approve_complaint(case_id: str, cid: int, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        c = load_complaint(db, case, cid)
        if c.status == "PREPARED":
            c.status = "APPROVED"
            events.append_event(db, case.id, "complaint_approved_by_user", {"complaint_id": c.id, "channel": c.channel}, actor="user")
        return case_view(db, case)

    @app.post("/cases/{case_id}/complaints/{cid}/filed")
    def mark_filed(case_id: str, cid: int, body: FiledIn, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        c = load_complaint(db, case, cid)
        if c.status != "APPROVED":
            raise HTTPException(409, "Approve the complaint first, then file it and enter the reference you received.")
        c.status, c.user_reference = "FILED", body.reference.strip()
        events.append_event(db, case.id, "complaint_filed_by_user", {"complaint_id": c.id, "channel": c.channel, "reference": c.user_reference}, actor="user")
        if case.state == "COMPLAINTS_PREPARED":
            case_service.transition(db, case, "TRACKING", "user", "user filed a complaint and recorded its reference")
        return case_view(db, case)

    @app.get("/cases/{case_id}/complaints/{cid}/pdf")
    def complaint_pdf(case_id: str, cid: int, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        c = load_complaint(db, case, cid)
        if not c.pdf_path or not Path(c.pdf_path).exists():
            raise HTTPException(404, "no PDF for this document")
        return FileResponse(c.pdf_path, media_type="application/pdf", filename=f"{c.channel}-{case.id}.pdf")

    @app.post("/cases/{case_id}/refund-received")
    def refund_received(case_id: str, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        try:
            scheduler.mark_refund_received(db, case)
        except states.IllegalTransition as exc:
            raise HTTPException(409, str(exc))
        return case_view(db, case)

    @app.post("/cases/{case_id}/mark-resolved")
    def mark_resolved(case_id: str, body: MarkResolvedIn = MarkResolvedIn(), db: Session = Depends(get_db)):
        """Closes any case (FRAUD or PAYMENT_ISSUE) once the user considers the matter settled --
        e.g. money recovered, satisfied with the outcome. Parallel to /refund-received, which is
        specifically for the payment-issue "refund arrived" wording."""
        case = load_case(db, case_id)
        try:
            scheduler.mark_case_resolved(db, case, note=body.note)
        except states.IllegalTransition as exc:
            raise HTTPException(409, str(exc))
        return case_view(db, case)

    @app.post("/cases/{case_id}/escalate")
    def escalate(case_id: str, body: EscalateIn, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        res = tools.execute(tools.ToolContext(db=db, case=case, services=svc, actor="user"), "escalate_to_human", {"reason": body.reason})
        if res.get("blocked"):
            raise HTTPException(409, res["reason"])
        return case_view(db, case)

    @app.get("/cases/{case_id}/audit")
    def audit(case_id: str, db: Session = Depends(get_db)):
        case = load_case(db, case_id)
        ok, broken = events.verify_chain(db, case.id)
        return {"chain_ok": ok, "first_broken_seq": broken, "state_matches_log": case_service.state_matches_log(db, case), "events": [
            {"seq": e.seq, "type": e.type, "actor": e.actor, "ts": ist_iso(e.ts), "payload": e.payload, "hash": e.hash, "prev_hash": e.prev_hash}
            for e in events.list_events(db, case.id)]}

    # ------------------------------------------------------------ voice
    AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/wav", "audio/wave", "audio/x-wav", "audio/mp4", "audio/mpeg"}

    @app.post("/transcribe")
    async def transcribe(file: UploadFile = File(...), language: str | None = Form(default=None)):
        if svc.transcriber is None:
            raise HTTPException(503, "Voice input needs OPENAI_API_KEY or GEMINI_API_KEY on the server (Claude has no audio support). Please type instead.")
        mime = (file.content_type or "").split(";")[0].strip()  # browsers send e.g. "audio/webm;codecs=opus"
        if mime not in AUDIO_TYPES:
            raise HTTPException(415, f"Unsupported audio type: {file.content_type}")
        data = await file.read()
        if not data or len(data) > MAX_UPLOAD:
            raise HTTPException(413, "Recording is empty or larger than 8 MB")
        log.info("POST /transcribe: %d bytes, %s, language=%s", len(data), mime, language)
        try:
            text = svc.transcriber.transcribe(data, mime, language)
        except Exception as exc:  # noqa: BLE001
            log.exception("transcription failed")
            raise HTTPException(502, f"Could not transcribe audio ({type(exc).__name__}). Please type instead.")
        log.info("/transcribe -> %r", text)
        return {"text": text}

    # ------------------------------------------------------------ check + registry
    @app.post("/check")
    def check(body: CheckIn, db: Session = Depends(get_db)):
        if not any([(body.upi_id or "").strip(), (body.message or "").strip(), (body.shop_name or "").strip()]):
            raise HTTPException(422, "Give a UPI ID, a message or a shop name")
        log.info("POST /check upi_id=%r shop_name=%r message_len=%d", body.upi_id, body.shop_name, len(body.message or ""))
        out = trust.run_check(db, svc, upi_id=body.upi_id, message=body.message, shop_name=body.shop_name, location_hint=body.location_hint)
        log.info("/check -> band=%s score=%s", out.get("band"), out.get("score"))
        return out

    @app.get("/registry/{vpa:path}")
    def registry_lookup(vpa: str, db: Session = Depends(get_db)):
        return registry.public_view(db, vpa)

    @app.get("/admin/cases")
    def all_cases(db: Session = Depends(get_db), _: None = Depends(admin)):
        """Every case in the database, newest first -- for looking at raw data without opening SQLite directly."""
        rows = db.execute(select(Case).order_by(Case.created_at.desc())).scalars().all()
        return [{
            "id": c.id, "case_type": c.case_type, "state": c.state, "language": c.language,
            "reporter_id": c.reporter_id, "created_at": ist_iso(c.created_at),
            "victim_name": (c.data or {}).get("victim_name"),
        } for c in rows]

    @app.get("/admin/registry")
    def registry_stats(db: Session = Depends(get_db), _: None = Depends(admin)):
        return registry.counts(db)

    @app.post("/admin/registry/{vpa:path}/review")
    def registry_review(vpa: str, body: ReviewIn, db: Session = Depends(get_db), _: None = Depends(admin)):
        try:
            registry.review(db, vpa, body.reviewer, body.decision, body.note)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return registry.public_view(db, vpa)

    # ------------------------------------------------------------ admin / demo
    @app.get("/admin/handoffs")
    def handoffs(db: Session = Depends(get_db), _: None = Depends(admin)):
        rows = db.execute(select(Case).where(Case.state == "ESCALATED").order_by(Case.created_at.desc())).scalars().all()
        out = []
        for c in rows:
            brief = next((e.payload for e in reversed(events.list_events(db, c.id)) if e.type == "handoff_created"), None)
            out.append({"case_id": c.id, "brief": brief})
        return out

    @app.post("/admin/handoffs/{case_id}/resolve")
    def resolve_handoff(case_id: str, body: ResolveHandoffIn, db: Session = Depends(get_db), _: None = Depends(admin)):
        """A reviewer closes out a case they've taken over, clearing it from the hand-off queue."""
        case = load_case(db, case_id)
        if case.state != "ESCALATED":
            raise HTTPException(409, f"Only an ESCALATED case can be resolved this way (case is {case.state})")
        if not body.resolver.strip():
            raise HTTPException(422, "A named resolver is required")
        events.append_event(db, case.id, "handoff_resolved", {"note": body.note}, actor=body.resolver)
        case_service.transition(db, case, "RESOLVED", body.resolver, body.note or "handoff resolved by reviewer")
        log.info("case=%s hand-off resolved by %s", case.id, body.resolver)
        return {"ok": True, "case": case_view(db, case)}

    @app.get("/admin/approvals")
    def pending_approvals(db: Session = Depends(get_db), _: None = Depends(admin)):
        rows = db.execute(select(Approval).where(Approval.status == "PENDING")).scalars().all()
        return [{"id": a.id, "case_id": a.case_id, "action": a.action, "reason": a.reason, "args": a.args} for a in rows]

    @app.post("/admin/clock/advance")
    def clock_advance(body: ClockIn, _: None = Depends(admin)):
        off = clock.advance(days=body.days, hours=body.hours)
        return {"demo_clock_offset_hours": round(off.total_seconds() / 3600, 1)}

    @app.post("/admin/clock/reset")
    def clock_reset(_: None = Depends(admin)):
        clock.reset()
        return {"demo_clock_offset_hours": 0}

    @app.post("/admin/process-deadlines")
    def process_deadlines(db: Session = Depends(get_db), _: None = Depends(admin)):
        return {"changed": scheduler.process_due_deadlines(db)}

    return app


app = create_app() if os.getenv("RAKSHAK_NO_AUTOAPP") != "1" else None
