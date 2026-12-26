"""Tamper-evident, hash-chained audit log."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from guidopress.models import AuditChainHead, AuditEvent, utcnow

GENESIS = "0" * 64


def _canonical(
    seq: int,
    actor_id: str,
    action: str,
    object_type: str,
    object_id: str,
    details: dict[str, Any],
    created_at: datetime,
    prev_hash: str,
) -> bytes:
    payload = {
        "seq": seq,
        "actor_id": actor_id,
        "action": action,
        "object_type": object_type,
        "object_id": object_id,
        "details": details,
        "created_at": created_at.isoformat(timespec="microseconds"),
        "prev_hash": prev_hash,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def compute_hash(**fields: Any) -> str:
    return hashlib.sha256(_canonical(**fields)).hexdigest()


def append(
    db: Session, actor_id: str, action: str, object_type: str, object_id: str, details: dict[str, Any] | None = None
) -> AuditEvent:
    """Append an event within the caller's transaction. The head row lock serialises writers."""
    head = db.execute(select(AuditChainHead).where(AuditChainHead.id == 1).with_for_update()).scalar_one_or_none()
    if head is None:
        head = AuditChainHead(id=1, seq=0, last_hash=GENESIS)
        db.add(head)
        db.flush()
    created = utcnow()
    fields: dict[str, Any] = {
        "seq": head.seq + 1,
        "actor_id": actor_id,
        "action": action,
        "object_type": object_type,
        "object_id": object_id,
        "details": details or {},
        "created_at": created,
        "prev_hash": head.last_hash,
    }
    digest = compute_hash(**fields)
    ev = AuditEvent(**fields, hash=digest)
    db.add(ev)
    head.seq = fields["seq"]
    head.last_hash = digest
    return ev


def verify(db: Session) -> tuple[bool, int, int | None]:
    prev = GENESIS
    expected_seq = 1
    count = 0
    for ev in db.scalars(select(AuditEvent).order_by(AuditEvent.seq)).yield_per(500):
        count += 1
        recomputed = compute_hash(
            seq=ev.seq,
            actor_id=ev.actor_id,
            action=ev.action,
            object_type=ev.object_type,
            object_id=ev.object_id,
            details=ev.details,
            created_at=ev.created_at,
            prev_hash=ev.prev_hash,
        )
        if ev.seq != expected_seq or ev.prev_hash != prev or recomputed != ev.hash:
            return False, count, ev.seq
        prev, expected_seq = ev.hash, expected_seq + 1
    head = db.get(AuditChainHead, 1)
    if head is not None and (head.seq != count or head.last_hash != prev):
        return False, count, count + 1  # truncation of the tail
    return True, count, None
