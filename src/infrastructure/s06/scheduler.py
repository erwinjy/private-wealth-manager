"""Database-backed singleton job leases for multi-process workers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from sqlalchemy import select

from src.infrastructure.s06.models import SchedulerLease


class SchedulerLocks:
    def acquire(self, session, job_name: str, owner_id: str, *, lease_seconds: int = 60,
                now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        query = select(SchedulerLease).where(SchedulerLease.job_name == job_name)
        if session.bind.dialect.name == "postgresql":
            query = query.with_for_update()
        row = session.scalar(query)
        until = (now + timedelta(seconds=lease_seconds)).isoformat()
        if row is None:
            session.add(SchedulerLease(job_name=job_name, owner_id=owner_id,
                                       lease_until=until, generation=1,
                                       updated_at=now.isoformat()))
            session.flush()
            return True
        current_until = datetime.fromisoformat(row.lease_until)
        if row.owner_id != owner_id and current_until > now:
            return False
        row.owner_id = owner_id
        row.lease_until = until
        row.generation += 1
        row.updated_at = now.isoformat()
        return True

    def release(self, session, job_name: str, owner_id: str,
                *, now: datetime | None = None) -> bool:
        row = session.get(SchedulerLease, job_name)
        if not row or row.owner_id != owner_id:
            return False
        row.lease_until = (now or datetime.now(timezone.utc)).isoformat()
        row.updated_at = row.lease_until
        return True
