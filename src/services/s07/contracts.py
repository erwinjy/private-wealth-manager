"""S07 typed contracts without a second persistence model."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
import hashlib
import json
from typing import Any


class IngestionReviewState(StrEnum):
    ACCEPTED = "ACCEPTED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    QUARANTINED = "QUARANTINED"


class RecurringStatus(StrEnum):
    CANDIDATE = "CANDIDATE"
    CONFIRMED = "CONFIRMED"
    IGNORED = "IGNORED"


class ReconciliationCode(StrEnum):
    MATCHED = "MATCHED"
    MISSING_IN_LEDGER = "MISSING_IN_LEDGER"
    MISSING_IN_SOURCE = "MISSING_IN_SOURCE"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    DATE_MISMATCH = "DATE_MISMATCH"
    DUPLICATE_SOURCE = "DUPLICATE_SOURCE"
    UNRESOLVED = "UNRESOLVED"


def _aware_iso(value: datetime | str, *, field_name: str) -> str:
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
    return dt.astimezone(timezone.utc).isoformat()


def decimal_money(value: Decimal | str | int) -> Decimal:
    if isinstance(value, float):
        raise ValueError("financial values must never use float")
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("financial values must be finite")
    return result


@dataclass(frozen=True)
class IngestionEnvelope:
    scope: str
    provider: str
    source_kind: str
    external_id: str
    payload_hash: str
    received_at: datetime | str
    observed_at: datetime | str
    effective_at: datetime | str | None
    event_type: str
    amount: Decimal | str | int
    currency: str
    merchant: str
    confidence: Decimal | str | int
    reference: str | None = None
    reference_verified: bool = False
    account_hint: str | None = None
    raw_evidence_id: int | None = None
    raw_locator: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        required = {
            "scope": self.scope, "provider": self.provider,
            "source_kind": self.source_kind, "external_id": self.external_id,
            "payload_hash": self.payload_hash, "event_type": self.event_type,
            "currency": self.currency, "merchant": self.merchant,
        }
        for name, value in required.items():
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
        if self.reference is not None and ":" not in self.reference:
            raise ValueError("reference must be namespaced")
        amount = decimal_money(self.amount)
        confidence = decimal_money(self.confidence)
        if amount < 0:
            raise ValueError("amount must be non-negative")
        if confidence < 0 or confidence > 1:
            raise ValueError("confidence must be between 0 and 1")
        _aware_iso(self.received_at, field_name="received_at")
        _aware_iso(self.observed_at, field_name="observed_at")
        if self.effective_at is not None:
            _aware_iso(self.effective_at, field_name="effective_at")

    @property
    def source_identity(self) -> str:
        raw = f"{self.scope}\0{self.provider}\0{self.external_id}".encode()
        return hashlib.sha256(raw).hexdigest()

    @property
    def stable_economic_fingerprint(self) -> str:
        payload = {
            "scope": self.scope,
            "event_type": self.event_type,
            "amount": str(decimal_money(self.amount)),
            "currency": self.currency,
            "merchant": self.merchant.strip().casefold(),
            "effective_at": (
                _aware_iso(self.effective_at, field_name="effective_at")
                if self.effective_at is not None else None
            ),
            "reference": self.reference if self.reference_verified else None,
        }
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    @property
    def review_state(self) -> IngestionReviewState:
        confidence = decimal_money(self.confidence)
        if confidence < Decimal("0.70"):
            return IngestionReviewState.QUARANTINED
        if not self.reference_verified or self.reference is None or confidence < Decimal("0.95"):
            return IngestionReviewState.REVIEW_REQUIRED
        return IngestionReviewState.ACCEPTED

    def ledger_event(self) -> dict[str, str]:
        effective = self.effective_at or self.observed_at
        return {
            "event_type": self.event_type,
            "amount": str(decimal_money(self.amount)),
            "currency": self.currency,
            "occurred_at": _aware_iso(effective, field_name="effective_at"),
            "merchant": self.merchant,
            "status": "PENDING",
        }


@dataclass(frozen=True)
class RecurringCandidate:
    pattern_key: str
    merchant_key: str
    direction: str
    currency: str
    cadence: str
    typical_amount: Decimal
    amount_tolerance: Decimal
    first_seen_at: str
    last_seen_at: str
    next_expected_start: str
    next_expected_end: str
    occurrence_count: int
    confidence: Decimal
    status: RecurringStatus
    evidence_transaction_ids: tuple[int, ...]
    computed_as_of: str


@dataclass(frozen=True)
class ReconciliationItem:
    code: ReconciliationCode
    identity: str
    source_ids: tuple[str, ...]
    canonical_ids: tuple[int, ...]
    source_amount: Decimal | None
    canonical_amount: Decimal | None
    currency: str | None
    source_effective_at: str | None
    canonical_effective_at: str | None
    explanation: str
