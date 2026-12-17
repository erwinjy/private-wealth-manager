"""Short-lived, read-only access to ONE admitted operations job.

This is not a financial session or a privileged helper credential. It cannot
submit, restart, roll back, refresh a login, or read another job. A separate
unprivileged listener can verify it while the business API is in maintenance.
"""
import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import urlsplit
from .contracts import Refused
from .release_contract import canonical, parse

DOMAIN = b'PWOS_OPERATIONS_PROGRESS_READ_V1\x00'
MAX_TTL_SECONDS = 7200


def _refuse():
    raise Refused('OPERATIONS_PROGRESS_ACCESS_DENIED')


def _encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _decode(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        _refuse()
    try:
        raw = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    except (ValueError, TypeError):
        _refuse()
    if _encode(raw) != value:
        _refuse()
    return raw


def _identity(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and all(ord(c) >= 32 for c in value)


def require_https_origin(origin):
    try:
        url = urlsplit(origin)
        valid = (isinstance(origin, str) and url.scheme == 'https' and url.hostname
                 and not url.username and not url.password and not url.query and not url.fragment
                 and url.path == '' and url.netloc == url.hostname + ((':' + str(url.port)) if url.port else '')
                 and re.fullmatch(r'[a-z0-9][a-z0-9.-]*', url.hostname) is not None
                 and (url.port is None or 1 <= url.port <= 65535))
    except (TypeError, ValueError, AttributeError):
        valid = False
    if not valid:
        raise Refused('OPERATIONS_PROGRESS_HTTPS_ORIGIN_REQUIRED')
    return origin


class ProgressAccess:
    def __init__(self, key, *, enrollment_sha256, origin, ttl_seconds=MAX_TTL_SECONDS):
        if not isinstance(key, bytes) or len(key) != 32:
            raise Refused('OPERATIONS_PROGRESS_PRIVATE_KEY_REQUIRED')
        if not isinstance(enrollment_sha256, str) or not re.fullmatch('[a-f0-9]{64}', enrollment_sha256):
            raise Refused('OPERATIONS_PROGRESS_ENROLLMENT_REQUIRED')
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_TTL_SECONDS:
            raise Refused('OPERATIONS_PROGRESS_TTL_INVALID')
        require_https_origin(origin)
        self._key = key
        self.enrollment = enrollment_sha256
        self.origin = origin
        self.ttl = ttl_seconds

    def issue(self, actor, household, job_id, *, now=None):
        if (not _identity(actor) or not _identity(household) or not isinstance(job_id, str)
                or not re.fullmatch('[a-f0-9]{32}', job_id)):
            _refuse()
        now = int(time.time()) if now is None else now
        if type(now) is not int or now < 0:
            _refuse()
        payload = {'v': 1, 'aud': self.enrollment, 'origin': self.origin, 'actor': actor,
                   'household': household, 'job': job_id, 'iat': now, 'exp': now + self.ttl,
                   'nonce': secrets.token_hex(16)}
        raw = canonical(payload)
        token = _encode(raw) + '.' + _encode(hmac.digest(self._key, DOMAIN + raw, 'sha256'))
        return {'job_id': job_id, 'endpoint': self.origin + '/operations/progress/' + job_id,
                'token': token, 'expires_at_epoch': payload['exp'], 'read_only': True}

    def verify(self, token, job_id, *, now=None):
        if not isinstance(token, str) or len(token) > 2048 or token.count('.') != 1:
            _refuse()
        encoded, signature = token.split('.')
        raw, supplied = _decode(encoded), _decode(signature)
        if len(supplied) != 32 or not hmac.compare_digest(supplied, hmac.digest(self._key, DOMAIN + raw, 'sha256')):
            _refuse()
        try:
            value = parse(raw)
        except Exception:
            _refuse()
        now = int(time.time()) if now is None else now
        if (type(value) is not dict or set(value) != {'v','aud','origin','actor','household','job','iat','exp','nonce'}
                or type(value['v']) is not int or value['v'] != 1 or type(now) is not int
                or value['aud'] != self.enrollment or value['origin'] != self.origin
                or not _identity(value['actor']) or not _identity(value['household'])
                or value['job'] != job_id or not isinstance(job_id, str) or not re.fullmatch('[a-f0-9]{32}', job_id)
                or type(value['iat']) is not int or type(value['exp']) is not int
                or not 0 <= value['iat'] <= now < value['exp']
                or not 1 <= value['exp'] - value['iat'] <= MAX_TTL_SECONDS
                or not isinstance(value['nonce'], str) or not re.fullmatch('[a-f0-9]{32}', value['nonce'])):
            _refuse()
        return {'user_id': value['actor'], 'household_id': value['household']}
