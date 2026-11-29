"""Append-only, hash-chained event log. State is replayed from here, so the audit trail is the source of truth."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import CaseEvent

GENESIS = "GENESIS"


def _json_native(payload: Any) -> Any:
    return json.loads(json.dumps(payload if payload is not None else {}, default=str, sort_keys=True))


def compute_hash(prev_hash: str, case_id: str, seq: int, type_: str, payload: dict, actor: str, ts: dt.datetime) -> str:
    body = json.dumps(
        {"prev": prev_hash, "case": case_id, "seq": seq, "type": type_, "payload": payload, "actor": actor, "ts": ts.isoformat()},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def append_event(db: Session, case_id: str, type_: str, payload: dict | None = None, actor: str = "system") -> CaseEvent:
    last = db.execute(
        select(CaseEvent).where(CaseEvent.case_id == case_id).order_by(CaseEvent.seq.desc()).limit(1)
    ).scalar_one_or_none()
    seq = (last.seq + 1) if last else 1
    prev = last.hash if last else GENESIS
    clean = _json_native(payload)
    ts = clock.now_utc()
    ev = CaseEvent(
        case_id=case_id, seq=seq, type=type_, payload=clean, actor=actor, ts=ts,
        prev_hash=prev, hash=compute_hash(prev, case_id, seq, type_, clean, actor, ts),
    )
    db.add(ev)
    db.flush()
    return ev


def list_events(db: Session, case_id: str) -> list[CaseEvent]:
    return list(db.execute(select(CaseEvent).where(CaseEvent.case_id == case_id).order_by(CaseEvent.seq)).scalars())


def verify_chain(db: Session, case_id: str) -> tuple[bool, int | None]:
    """Returns (ok, first_broken_seq)."""
    prev = GENESIS
    for ev in list_events(db, case_id):
        if ev.prev_hash != prev or ev.hash != compute_hash(prev, ev.case_id, ev.seq, ev.type, ev.payload, ev.actor, ev.ts):
            return False, ev.seq
        prev = ev.hash
    return True, None


def replay_state(events: list[CaseEvent]) -> str:
    state = "REPORTED"
    for ev in events:
        if ev.type == "state_changed":
            state = ev.payload["to"]
    return state
