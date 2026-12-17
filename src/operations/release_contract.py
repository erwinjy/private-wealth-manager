"""Platform-neutral signed release validation foundation; never deploys.

Not connected to production/UI yet. Public keys must be explicitly enrolled
outside an untrusted update feed. Signing private keys are never generated here.
"""
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

MAX_ENVELOPE = 65536
ARTIFACT_ROLES = {'source_zip', 'static_zip', 'desktop_setup'}
MANIFEST_FIELDS = {'format', 'release_id', 'channel', 'sequence', 'published_at', 'expires_at',
                   'supported_current_releases', 'schema', 'financial_behavior_change', 'artifacts'}
ARTIFACT_FIELDS = {'role', 'filename', 'sha256', 'bytes'}
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')


class UpdateRefused(ValueError):
    """Stable typed refusal code; no secret or uncontrolled error payload."""


def require(ok, code):
    if not ok:
        raise UpdateRefused(code)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'DUPLICATE_JSON_KEY')
        result[key] = value
    return result


def parse(data):
    try:
        return json.loads(data, object_pairs_hook=unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(UpdateRefused('NONFINITE_JSON')))
    except UpdateRefused:
        raise
    except (ValueError, UnicodeError):
        raise UpdateRefused('MALFORMED_JSON') from None


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def timestamp(value):
    require(type(value) is str and len(value) <= 40, 'TIMESTAMP_REQUIRED')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise UpdateRefused('INVALID_TIMESTAMP') from None
    require(result.tzinfo is not None and result.utcoffset() is not None, 'TIMEZONE_REQUIRED')
    return result.astimezone(timezone.utc)


@dataclass(frozen=True)
class Artifact:
    role: str
    filename: str
    sha256: str
    bytes: int


@dataclass(frozen=True)
class ValidatedRelease:
    release_id: str
    sequence: int
    manifest_sha256: str
    current_release: str
    artifacts: tuple[Artifact, ...]
    # Validation only. This must NEVER be presented as installation success.
    status: str = 'SIGNATURE_AND_CONTRACT_VALIDATED_NOT_DEPLOYED'


def verify_release(envelope_bytes, *, trusted_public_keys, expected_channel,
                   current_release, highest_seen_sequence, now):
    require(type(envelope_bytes) is bytes and 0 < len(envelope_bytes) <= MAX_ENVELOPE, 'ENVELOPE_BOUND')
    require(isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None,
            'EXPLICIT_AWARE_OPERATIONAL_TIME_REQUIRED')
    require(type(highest_seen_sequence) is int and highest_seen_sequence >= 0, 'TRUSTED_SEQUENCE_REQUIRED')
    envelope = parse(envelope_bytes)
    require(type(envelope) is dict and set(envelope) == {'key_id', 'manifest', 'signature'}, 'ENVELOPE_FIELDS')
    key_id = envelope['key_id']
    require(type(key_id) is str and ID.fullmatch(key_id) and key_id in trusted_public_keys, 'UNTRUSTED_SIGNING_KEY')
    key = trusted_public_keys[key_id]
    require(type(key) is bytes and len(key) == 32, 'INVALID_ENROLLED_KEY')
    require(type(envelope['manifest']) is dict and type(envelope['signature']) is str, 'SIGNED_PAYLOAD_REQUIRED')
    payload = canonical(envelope['manifest'])
    try:
        signature = base64.b64decode(envelope['signature'], validate=True)
        require(len(signature) == 64, 'INVALID_SIGNATURE')
        Ed25519PublicKey.from_public_bytes(key).verify(signature, payload)
    except (InvalidSignature, ValueError):
        raise UpdateRefused('INVALID_SIGNATURE') from None
    manifest = envelope['manifest']
    require(set(manifest) == MANIFEST_FIELDS and manifest['format'] == 'PWOS_RELEASE_CHANNEL_V1', 'MANIFEST_FIELDS')
    require(type(manifest['release_id']) is str and ID.fullmatch(manifest['release_id']), 'INVALID_RELEASE_ID')
    require(type(expected_channel) is str and manifest['channel'] == expected_channel, 'CHANNEL_MISMATCH')
    require(type(manifest['sequence']) is int and manifest['sequence'] > highest_seen_sequence, 'STALE_OR_ROLLBACK_RELEASE')
    require(manifest['schema'] == 14 and type(manifest['schema']) is int
            and manifest['financial_behavior_change'] is False, 'SEPARATE_BASELINE_IMPACT_REVIEW_REQUIRED')
    published, expires = timestamp(manifest['published_at']), timestamp(manifest['expires_at'])
    now = now.astimezone(timezone.utc)
    require(published <= now < expires and published < expires, 'RELEASE_NOT_CURRENT')
    compatible = manifest['supported_current_releases']
    require(type(compatible) is list and 1 <= len(compatible) <= 64
            and all(type(item) is str and ID.fullmatch(item) for item in compatible)
            and len(set(compatible)) == len(compatible) and current_release in compatible, 'CURRENT_RELEASE_INCOMPATIBLE')
    rows = manifest['artifacts']
    require(type(rows) is list and len(rows) == 3, 'EXACT_ARTIFACT_SET_REQUIRED')
    roles, names, artifacts = set(), set(), []
    for item in rows:
        require(type(item) is dict and set(item) == ARTIFACT_FIELDS, 'ARTIFACT_FIELDS')
        role, name, digest, size = (item[field] for field in ('role', 'filename', 'sha256', 'bytes'))
        require(type(role) is str and role in ARTIFACT_ROLES and role not in roles, 'ARTIFACT_ROLE')
        require(type(name) is str and ID.fullmatch(name) and '..' not in name and name not in names,
                'ARTIFACT_FILENAME')
        require(name.endswith('.exe' if role == 'desktop_setup' else '.zip'), 'ARTIFACT_EXTENSION')
        require(type(digest) is str and HASH.fullmatch(digest), 'ARTIFACT_HASH')
        require(type(size) is int and 0 < size <= 512*1024*1024, 'ARTIFACT_SIZE')
        roles.add(role); names.add(name)
        artifacts.append(Artifact(role, name, digest, size))
    require(roles == ARTIFACT_ROLES, 'EXACT_ARTIFACT_SET_REQUIRED')
    return ValidatedRelease(manifest['release_id'], manifest['sequence'], hashlib.sha256(payload).hexdigest(),
                            current_release, tuple(artifacts))


def verify_download(stream, artifact):
    """Hash an already-open untrusted download stream with a strict size bound.

    Does not extract, install, execute, write or decide storage location.
    Caller must use a safe staging descriptor and revalidate before activation.
    """
    require(isinstance(artifact, Artifact), 'VALIDATED_ARTIFACT_REQUIRED')
    count, sha = 0, hashlib.sha256()
    while True:
        chunk = stream.read(min(65536, artifact.bytes-count+1))
        require(type(chunk) is bytes, 'BINARY_DOWNLOAD_REQUIRED')
        if not chunk:
            break
        count += len(chunk)
        require(count <= artifact.bytes, 'DOWNLOAD_SIZE_MISMATCH')
        sha.update(chunk)
    require(count == artifact.bytes and sha.hexdigest() == artifact.sha256, 'DOWNLOAD_HASH_OR_SIZE_MISMATCH')
    return {'status': 'ARTIFACT_BYTES_VERIFIED_NOT_INSTALLED', 'sha256': sha.hexdigest(), 'bytes': count}
