from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from . import clock


def _uuid() -> str:
    return uuid.uuid4().hex[:12]


class Case(Base):
    __tablename__ = "cases"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    case_type: Mapped[str] = mapped_column(String(24), default="FRAUD")
    state: Mapped[str] = mapped_column(String(32), default="REPORTED")  # projection of the event log
    language: Mapped[str] = mapped_column(String(8), default="en")
    reporter_id: Mapped[str] = mapped_column(String(64), default="anonymous")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)


class CaseEvent(Base):
    """Append-only, hash-chained. The case state is derived from these rows."""

    __tablename__ = "case_events"
    __table_args__ = (UniqueConstraint("case_id", "seq"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    actor: Mapped[str] = mapped_column(String(32))
    ts: Mapped[dt.datetime] = mapped_column(DateTime)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    role: Mapped[str] = mapped_column(String(12))  # user | assistant | system
    content: Mapped[str] = mapped_column(Text)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    source: Mapped[str] = mapped_column(String(16))  # screenshot | manual
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extracted: Mapped[dict] = mapped_column(JSON, default=dict)  # what the model read (never edited)
    confidence: Mapped[dict] = mapped_column(JSON, default=dict)
    issues: Mapped[list] = mapped_column(JSON, default=list)  # validator / confidence problems
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed_values: Mapped[dict] = mapped_column(JSON, default=dict)  # what the user signed off on
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)


class Deadline(Base):
    __tablename__ = "deadlines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    due_at: Mapped[dt.datetime] = mapped_column(DateTime)  # naive UTC
    status: Mapped[str] = mapped_column(String(12), default="PENDING")  # PENDING | DUE | DONE | MISSED
    note: Mapped[str] = mapped_column(String(255), default="")
    source_url: Mapped[str | None] = mapped_column(String(255), nullable=True)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    action: Mapped[str] = mapped_column(String(48))
    args: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(12), default="PENDING")  # PENDING | APPROVED | REJECTED
    approver: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_at: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class Complaint(Base):
    __tablename__ = "complaints"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    channel: Mapped[str] = mapped_column(String(32))  # bank | cyber_1930 | npci | paytm_ticket | victim_summary
    text: Mapped[str] = mapped_column(Text)
    narrative_source: Mapped[str] = mapped_column(String(12), default="template")  # llm | template
    status: Mapped[str] = mapped_column(String(16), default="PREPARED")  # PREPARED | APPROVED | FILED
    user_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)  # real ref typed by the user
    pdf_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)


class Policy(Base):
    __tablename__ = "policies"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    source_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class UpiHandle(Base):
    __tablename__ = "upi_handles"
    handle: Mapped[str] = mapped_column(String(48), primary_key=True)  # without '@', lowercase
    app: Mapped[str] = mapped_column(String(64))
    psp_bank: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(128), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)


class UpiReport(Base):
    __tablename__ = "upi_reports"
    __table_args__ = (UniqueConstraint("vpa", "reporter_hash"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vpa: Mapped[str] = mapped_column(String(128), index=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"))
    reporter_hash: Mapped[str] = mapped_column(String(64))
    utr: Mapped[str] = mapped_column(String(16))
    amount_inr: Mapped[float] = mapped_column(Float)
    scam_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=clock.now_utc)


class VpaReputation(Base):
    __tablename__ = "vpa_reputation"
    vpa: Mapped[str] = mapped_column(String(128), primary_key=True)
    distinct_reporters: Mapped[int] = mapped_column(Integer, default=0)
    total_amount_inr: Mapped[float] = mapped_column(Float, default=0.0)
    first_reported_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_reported_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="none")  # none | reported | under_review | confirmed
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
