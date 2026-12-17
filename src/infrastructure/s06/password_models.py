"""Additive authentication storage; never part of financial Schema 14."""
from sqlalchemy import Boolean, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column
from src.infrastructure.s06.models import S06Base


class PasswordIdentity(S06Base):
    __tablename__ = 'password_identities'
    user_id: Mapped[str] = mapped_column(ForeignKey('server_users.id'), primary_key=True)
    username: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    device_id: Mapped[str] = mapped_column(ForeignKey('authorized_devices.id'), unique=True, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class PasswordAuditEvent(S06Base):
    __tablename__ = 'password_audit_events'
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('server_users.id'), nullable=False)
    device_id: Mapped[str] = mapped_column(ForeignKey('authorized_devices.id'), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_at: Mapped[str] = mapped_column(Text, nullable=False)
