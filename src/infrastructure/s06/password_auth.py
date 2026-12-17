"""Password adapter for the existing scoped, revocable S06 session authority.

No self-registration, household input, financial writes, plaintext persistence,
or independent session implementation. Enrollment proves an existing device.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets
import threading
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from src.infrastructure.s06.auth import AuthenticationError, RateLimitExceeded, SessionTokens, _iso, _parse
from src.infrastructure.s06.models import AuthAttempt, AuthorizedDevice, ServerSession, ServerUser
from src.infrastructure.s06.password_models import PasswordAuditEvent, PasswordIdentity

N, R, P = 131072, 8, 1
_slots = threading.BoundedSemaphore(2)
_DUMMY_SALT = bytes.fromhex('9c6fd92e091a4582a16edaa158c9811e')


def username_key(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{2,63}', value):
        raise ValueError('用户名须为 3–64 位字母、数字、点、下划线或短横线。')
    return value.lower()


def password_bytes(value):
    # No trimming, normalization, truncation or special-character composition rule.
    raw = value.encode('utf-8')
    if not 15 <= len(value) <= 128 or len(raw) > 512 or '\x00' in value:
        raise ValueError('密码须为 15–128 个字符；可使用中文、空格或密码短语。')
    return raw


def _derive(raw, salt):
    if not _slots.acquire(blocking=False):
        raise RateLimitExceeded('authentication capacity exceeded; retry later')
    try:
        return hashlib.scrypt(raw, salt=salt, n=N, r=R, p=P, maxmem=256 * 1024 * 1024, dklen=32)
    finally:
        _slots.release()


def hash_password(value):
    salt = secrets.token_bytes(16)
    digest = _derive(password_bytes(value), salt)
    return f'scrypt${N}${R}${P}${salt.hex()}${digest.hex()}'


def verify_password(value, encoded):
    raw = password_bytes(value)
    valid = False
    salt, expected = _DUMMY_SALT, bytes(32)
    if encoded:
        parts = encoded.split('$')
        if len(parts) == 6 and parts[:4] == ['scrypt', str(N), str(R), str(P)]:
            try:
                candidate_salt, candidate_hash = bytes.fromhex(parts[4]), bytes.fromhex(parts[5])
                if len(candidate_salt) == 16 and len(candidate_hash) == 32:
                    salt, expected, valid = candidate_salt, candidate_hash, True
            except ValueError:
                pass
    actual = _derive(raw, salt)
    return hmac.compare_digest(actual, expected) and valid


class PasswordAuthService:
    def __init__(self, authority):
        self.auth = authority
        self.db = authority.db

    def _rate_check(self, session, username, source, now):
        cutoff = _iso(now - timedelta(minutes=5))
        # Database counts, not unbounded materialization; both account and source
        # buckets prevent rotating usernames or IPs from bypassing the limit.
        for predicate in (AuthAttempt.device_id == 'password:' + username,
                          AuthAttempt.source_fingerprint == source):
            count = session.scalar(select(func.count()).select_from(AuthAttempt).where(
                predicate, AuthAttempt.succeeded.is_(False), AuthAttempt.attempted_at >= cutoff))
            if count >= self.auth.rate_limit:
                raise RateLimitExceeded('authentication rate limit exceeded')

    def enroll(self, *, username, password, device_id, device_credential, source, now=None):
        name = username_key(username)
        password_bytes(password)
        now = now or datetime.now(timezone.utc)
        failure, result = None, None
        try:
            with self.db.atomic() as session:
                self._rate_check(session, name, source, now)
                self.auth._rate_check(session, device_id, source, now)
                device = session.get(AuthorizedDevice, device_id)
                valid = bool(device and not device.revoked_at and not device.lost_at and
                             hmac.compare_digest(device.credential_hash, self.auth._digest(device_credential)))
                user = session.get(ServerUser, device.user_id, with_for_update=True) if valid else None
                valid = bool(valid and user and user.active)
                session.add(AuthAttempt(device_id=device_id, source_fingerprint=source,
                                        succeeded=valid, attempted_at=_iso(now)))
                if not valid:
                    failure = 'existing authorization is required'
                elif session.get(PasswordIdentity, user.id) or session.scalar(select(PasswordIdentity).where(
                        PasswordIdentity.username == name)):
                    failure = 'password enrollment unavailable; use existing login or authorized recovery'
                else:
                    digest = hash_password(password)
                    # A revocable login channel within the SAME user/household,
                    # not a new user or financial account. Never export its token.
                    channel = AuthorizedDevice(id=str(uuid4()), user_id=user.id,
                        label='Username/password login', credential_hash=self.auth._digest(secrets.token_urlsafe(48)))
                    session.add(channel)
                    session.flush()
                    session.add(PasswordIdentity(user_id=user.id, username=name,
                        password_hash=digest, device_id=channel.id, active=True, created_at=_iso(now)))
                    session.add(PasswordAuditEvent(id=str(uuid4()), user_id=user.id, device_id=device.id,
                        action='PASSWORD_ENROLLED_EXISTING_IDENTITY', recorded_at=_iso(now)))
                    result = self.auth._new_session(session, user.id, channel.id, now)
        except IntegrityError:
            raise AuthenticationError('password enrollment unavailable') from None
        if failure:
            raise AuthenticationError(failure)
        return result

    def login(self, *, username, password, source, now=None):
        name = username_key(username)
        password_bytes(password)
        now = now or datetime.now(timezone.utc)
        result = None
        with self.db.atomic() as session:
            self._rate_check(session, name, source, now)
            identity = session.scalar(select(PasswordIdentity).where(PasswordIdentity.username == name))
            valid = verify_password(password, identity.password_hash if identity else None)
            user = session.get(ServerUser, identity.user_id) if identity else None
            device = session.get(AuthorizedDevice, identity.device_id) if identity else None
            valid = bool(valid and identity and identity.active and user and user.active and
                         device and not device.revoked_at and not device.lost_at)
            session.add(AuthAttempt(device_id='password:' + name, source_fingerprint=source,
                                    succeeded=valid, attempted_at=_iso(now)))
            if valid:
                result = self.auth._new_session(session, user.id, device.id, now)
        if result is None:
            raise AuthenticationError('username or password is invalid')
        return result

    def resume(self, access_token, *, now=None):
        """Recover in-memory UI tokens; never extend the original absolute TTL.

        Requires same-origin custom-header POST at the API boundary. No token is
        put in localStorage. An expired access cookie cannot resume a session.
        """
        now = now or datetime.now(timezone.utc)
        identity = self.auth.validate(access_token, now=now)
        with self.db.atomic() as session:
            record = session.get(ServerSession, identity['session_id'], with_for_update=True)
            if (not record or record.revoked_at or record.access_hash != self.auth._digest(access_token)
                    or any(now >= _parse(value) for value in (
                        record.access_expires_at, record.idle_expires_at, record.expires_at))):
                raise AuthenticationError('session unavailable')
            refresh, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
            record.previous_refresh_hash = record.refresh_hash
            record.refresh_hash = self.auth._digest(refresh)
            record.csrf_hash = self.auth._digest(csrf)
            record.revision += 1
            return SessionTokens(record.id, access_token, refresh, csrf, record.access_expires_at)
