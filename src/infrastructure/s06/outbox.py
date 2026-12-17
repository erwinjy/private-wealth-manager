"""Transactional outbox and idempotent consumption primitives."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from sqlalchemy import and_, or_, select
from src.infrastructure.s06.models import OutboxConsumption, OutboxMessage


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Outbox:
    def enqueue(self, session, event_type: str, payload: dict, *, event_id: str | None = None,
                now: datetime | None = None) -> str:
        event_id = event_id or str(uuid4())
        now = now or _now()
        session.add(OutboxMessage(
            event_id=event_id, event_type=event_type,
            payload_json=json.dumps(payload, sort_keys=True, separators=(",", ":")),
            state="PENDING", retry_count=0,
            next_attempt_at=now.isoformat(), created_at=now.isoformat()))
        return event_id

    def claim(self, session, worker_id: str, *, lease_seconds: int = 60,
              now: datetime | None = None) -> OutboxMessage | None:
        now = now or _now()
        query = select(OutboxMessage).where(or_(
            and_(OutboxMessage.state.in_(("PENDING", "RETRY")),
                 OutboxMessage.next_attempt_at <= now.isoformat()),
            and_(OutboxMessage.state == "PROCESSING",
                 OutboxMessage.locked_until <= now.isoformat()),
        )).order_by(OutboxMessage.created_at, OutboxMessage.id).limit(1)
        if session.bind.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        item = session.scalar(query)
        if not item:
            return None
        item.state = "PROCESSING"
        item.locked_by = worker_id
        item.locked_until = (now + timedelta(seconds=lease_seconds)).isoformat()
        return item

    def complete(self, session, item: OutboxMessage, consumer: str,
                 *, now: datetime | None = None) -> bool:
        existing = session.scalar(select(OutboxConsumption).where(
            OutboxConsumption.consumer == consumer,
            OutboxConsumption.event_id == item.event_id))
        if existing:
            return False
        consumed = OutboxConsumption(consumer=consumer, event_id=item.event_id,
                                     consumed_at=(now or _now()).isoformat())
        session.add(consumed)
        session.flush()
        item.state = "DONE"
        item.completed_at = (now or _now()).isoformat()
        item.locked_by = None
        item.locked_until = None
        return True

    def fail(self, item: OutboxMessage, error_code: str, *, terminal: bool = False,
             now: datetime | None = None) -> None:
        now = now or _now()
        item.retry_count += 1
        item.last_error_code = error_code
        item.state = "DEAD_LETTER" if terminal else "RETRY"
        item.next_attempt_at = (now + timedelta(seconds=min(3600, 2 ** item.retry_count))).isoformat()
        item.locked_by = None
        item.locked_until = None
