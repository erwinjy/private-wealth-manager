"""Operational S06 tables, intentionally separate from financial truth tables."""
from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import Boolean, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class S06Base(DeclarativeBase):
    pass


class ServerUser(S06Base):
    __tablename__ = "server_users"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    household_id: Mapped[str] = mapped_column(Text, index=True)
    financial_scope: Mapped[str] = mapped_column(Text, index=True)
    display_name: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[str] = mapped_column(Text, default=utcnow)


class AuthorizedDevice(S06Base):
    __tablename__ = "authorized_devices"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("server_users.id"), index=True)
    label: Mapped[str] = mapped_column(Text)
    credential_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text, default=utcnow)
    revoked_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    lost_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class ServerSession(S06Base):
    __tablename__ = "server_sessions"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("server_users.id"), index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("authorized_devices.id"), index=True)
    access_hash: Mapped[str] = mapped_column(Text, unique=True)
    refresh_hash: Mapped[str] = mapped_column(Text, unique=True)
    previous_refresh_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    csrf_hash: Mapped[str] = mapped_column(Text)
    issued_at: Mapped[str] = mapped_column(Text)
    last_seen_at: Mapped[str] = mapped_column(Text)
    idle_expires_at: Mapped[str] = mapped_column(Text)
    access_expires_at: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[str] = mapped_column(Text)
    revoked_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class AuthAttempt(S06Base):
    __tablename__ = "auth_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(Text, index=True)
    source_fingerprint: Mapped[str] = mapped_column(Text, index=True)
    succeeded: Mapped[bool] = mapped_column(Boolean)
    attempted_at: Mapped[str] = mapped_column(Text, index=True)


class OutboxMessage(S06Base):
    __tablename__ = "transactional_outbox"
    __table_args__ = (
        UniqueConstraint("event_id"),
        Index("ix_outbox_ready", "state", "next_attempt_at", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text, index=True)
    payload_json: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, default="PENDING")
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[str] = mapped_column(Text, default=utcnow)
    next_attempt_at: Mapped[str] = mapped_column(Text, default=utcnow)
    locked_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_until: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)


class OutboxConsumption(S06Base):
    __tablename__ = "outbox_consumptions"
    __table_args__ = (UniqueConstraint("consumer", "event_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    consumer: Mapped[str] = mapped_column(Text)
    event_id: Mapped[str] = mapped_column(Text)
    consumed_at: Mapped[str] = mapped_column(Text, default=utcnow)


class SchedulerLease(S06Base):
    __tablename__ = "scheduler_leases"
    job_name: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Text)
    lease_until: Mapped[str] = mapped_column(Text, index=True)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[str] = mapped_column(Text, default=utcnow)


class OperationalEvent(S06Base):
    __tablename__ = "operational_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_code: Mapped[str] = mapped_column(Text, index=True)
    severity: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    component: Mapped[str] = mapped_column(Text)
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[str] = mapped_column(Text, default=utcnow, index=True)


class HouseholdScopeBinding(S06Base):
    """Server-side tenant binding; a financial scope has exactly one household."""
    __tablename__ = "household_scope_bindings"
    household_id: Mapped[str] = mapped_column(Text, primary_key=True)
    financial_scope: Mapped[str] = mapped_column(Text, unique=True, index=True)
    created_at: Mapped[str] = mapped_column(Text, default=utcnow)
