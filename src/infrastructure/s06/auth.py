"""Device-bound, revocable server sessions with refresh-token replay defense."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from uuid import uuid4

from sqlalchemy import select

from src.infrastructure.s06.models import (
    AuthAttempt, AuthorizedDevice, HouseholdScopeBinding, ServerSession, ServerUser,
)


class AuthenticationError(RuntimeError):
    code = "AUTHENTICATION_REQUIRED"


class RateLimitExceeded(AuthenticationError):
    code = "RATE_LIMITED"


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("authentication timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise AuthenticationError("stored session timestamp is invalid")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class SessionTokens:
    session_id: str
    access_token: str
    refresh_token: str
    csrf_token: str
    expires_at: str


class AuthService:
    def __init__(self, db, signing_key: bytes, *, access_minutes: int = 15,
                 idle_minutes: int = 30, absolute_hours: int = 24,
                 rate_limit: int = 8):
        if len(signing_key) < 32:
            raise ValueError("session signing key must be at least 32 bytes")
        self.db = db
        self.signing_key = signing_key
        self.access_minutes = access_minutes
        self.idle_minutes = idle_minutes
        self.absolute_hours = absolute_hours
        self.rate_limit = rate_limit

    def _digest(self, value: str) -> str:
        return hmac.new(self.signing_key, value.encode("utf-8"), hashlib.sha256).hexdigest()

    def provision(self, *, household_id: str, display_name: str, label: str,
                  financial_scope: str | None = None) -> dict:
        household_id = str(household_id).strip()
        financial_scope = str(financial_scope or f"household:{household_id}").strip()
        if not household_id or not financial_scope:
            raise AuthenticationError("household and financial scope are required")
        credential = secrets.token_urlsafe(48)
        user_id, device_id = str(uuid4()), str(uuid4())
        with self.db.atomic() as session:
            binding = session.get(HouseholdScopeBinding, household_id)
            conflicting = session.scalar(select(HouseholdScopeBinding).where(
                HouseholdScopeBinding.financial_scope == financial_scope,
                HouseholdScopeBinding.household_id != household_id))
            if conflicting or (binding and binding.financial_scope != financial_scope):
                raise AuthenticationError("household financial scope binding conflicts")
            if binding is None:
                session.add(HouseholdScopeBinding(
                    household_id=household_id, financial_scope=financial_scope))
            session.add(ServerUser(id=user_id, household_id=household_id,
                                   financial_scope=financial_scope,
                                   display_name=display_name, active=True))
            # The S06 models deliberately do not declare an ORM relationship between
            # ServerUser and AuthorizedDevice.  Make the FK write order explicit so
            # PostgreSQL never sees the child row before the parent.  The surrounding
            # atomic transaction still rolls the parent back if device creation fails.
            session.flush()
            session.add(AuthorizedDevice(id=device_id, user_id=user_id, label=label,
                                         credential_hash=self._digest(credential)))
        return {"user_id": user_id, "device_id": device_id,
                "device_credential": credential}

    def _rate_check(self, session, device_id: str, source: str, now: datetime) -> None:
        cutoff = _iso(now - timedelta(minutes=5))
        failures = session.scalars(select(AuthAttempt).where(
            AuthAttempt.device_id == device_id,
            AuthAttempt.source_fingerprint == source,
            AuthAttempt.succeeded.is_(False),
            AuthAttempt.attempted_at >= cutoff,
        )).all()
        if len(failures) >= self.rate_limit:
            raise RateLimitExceeded("authentication rate limit exceeded")

    def login(self, *, device_id: str, device_credential: str,
              source_fingerprint: str, now: datetime | None = None) -> SessionTokens:
        now = now or datetime.now(timezone.utc)
        result = None
        failure = None
        with self.db.atomic() as session:
            self._rate_check(session, device_id, source_fingerprint, now)
            device = session.get(AuthorizedDevice, device_id)
            valid = bool(device and not device.revoked_at and not device.lost_at and
                         hmac.compare_digest(device.credential_hash,
                                             self._digest(device_credential)))
            session.add(AuthAttempt(device_id=device_id,
                                    source_fingerprint=source_fingerprint,
                                    succeeded=valid, attempted_at=_iso(now)))
            if not valid:
                failure = "invalid or revoked device credential"
            else:
                user = session.get(ServerUser, device.user_id)
                if not user or not user.active:
                    failure = "user is unavailable"
                else:
                    result = self._new_session(session, user.id, device.id, now)
        if failure:
            raise AuthenticationError(failure)
        return result

    def _new_session(self, session, user_id: str, device_id: str,
                     now: datetime) -> SessionTokens:
        access, refresh, csrf = (secrets.token_urlsafe(48) for _ in range(3))
        session_id = str(uuid4())
        absolute = now + timedelta(hours=self.absolute_hours)
        session.add(ServerSession(
            id=session_id, user_id=user_id, device_id=device_id,
            access_hash=self._digest(access), refresh_hash=self._digest(refresh),
            previous_refresh_hash=None, csrf_hash=self._digest(csrf),
            issued_at=_iso(now), last_seen_at=_iso(now),
            idle_expires_at=_iso(now + timedelta(minutes=self.idle_minutes)),
            access_expires_at=_iso(now + timedelta(minutes=self.access_minutes)),
            expires_at=_iso(absolute), revision=1,
        ))
        return SessionTokens(session_id, access, refresh, csrf,
                             _iso(now + timedelta(minutes=self.access_minutes)))

    def validate(self, access_token: str, *, now: datetime | None = None):
        now = now or datetime.now(timezone.utc)
        digest = self._digest(access_token)
        with self.db.session() as session:
            record = session.scalar(select(ServerSession).where(
                ServerSession.access_hash == digest))
            if not record or record.revoked_at:
                raise AuthenticationError("session is invalid or revoked")
            device = session.get(AuthorizedDevice, record.device_id)
            user = session.get(ServerUser, record.user_id)
            if not device or device.revoked_at or device.lost_at or not user or not user.active:
                raise AuthenticationError("device or user is revoked")
            if (now >= _parse(record.access_expires_at) or
                    now >= _parse(record.expires_at) or
                    now >= _parse(record.idle_expires_at)):
                raise AuthenticationError("session expired")
            return {"session_id": record.id, "user_id": user.id,
                    "device_id": device.id, "household_id": user.household_id,
                    "financial_scope": user.financial_scope,
                    "csrf_hash": record.csrf_hash, "revision": record.revision}

    def verify_csrf(self, identity: dict, csrf_token: str) -> None:
        if not csrf_token or not hmac.compare_digest(identity["csrf_hash"],
                                                     self._digest(csrf_token)):
            raise AuthenticationError("CSRF validation failed")

    def rotate_refresh(self, refresh_token: str, *, now: datetime | None = None) -> SessionTokens:
        now = now or datetime.now(timezone.utc)
        digest = self._digest(refresh_token)
        replay_detected = False
        result = None
        with self.db.atomic() as session:
            replay = session.scalar(select(ServerSession).where(
                ServerSession.previous_refresh_hash == digest).with_for_update())
            if replay:
                replay.revoked_at = _iso(now)
                replay_detected = True
            else:
                record = session.scalar(select(ServerSession).where(
                    ServerSession.refresh_hash == digest).with_for_update())
                if (not record or record.revoked_at or now >= _parse(record.expires_at)
                        or now >= _parse(record.idle_expires_at)):
                    raise AuthenticationError("refresh token is invalid")
                device = session.get(AuthorizedDevice, record.device_id)
                user = session.get(ServerUser, record.user_id)
                if not device or device.revoked_at or device.lost_at or not user or not user.active:
                    raise AuthenticationError("device or user is revoked")
                access, refresh, csrf = (secrets.token_urlsafe(48) for _ in range(3))
                record.access_hash = self._digest(access)
                record.previous_refresh_hash = record.refresh_hash
                record.refresh_hash = self._digest(refresh)
                record.csrf_hash = self._digest(csrf)
                record.last_seen_at = _iso(now)
                record.idle_expires_at = _iso(now + timedelta(minutes=self.idle_minutes))
                record.access_expires_at = _iso(now + timedelta(minutes=self.access_minutes))
                record.revision += 1
                result = SessionTokens(record.id, access, refresh, csrf,
                                       record.access_expires_at)
        if replay_detected:
            raise AuthenticationError("refresh token replay detected")
        return result

    def logout(self, session_id: str, *, now: datetime | None = None) -> None:
        with self.db.atomic() as session:
            record = session.get(ServerSession, session_id)
            if record and not record.revoked_at:
                record.revoked_at = _iso(now or datetime.now(timezone.utc))

    def revoke_device(self, device_id: str, *, lost: bool = False,
                      now: datetime | None = None) -> None:
        timestamp = _iso(now or datetime.now(timezone.utc))
        with self.db.atomic() as session:
            device = session.get(AuthorizedDevice, device_id)
            if not device:
                raise AuthenticationError("device not found")
            device.revoked_at = timestamp
            if lost:
                device.lost_at = timestamp
            for record in session.scalars(select(ServerSession).where(
                    ServerSession.device_id == device_id,
                    ServerSession.revoked_at.is_(None))).all():
                record.revoked_at = timestamp
