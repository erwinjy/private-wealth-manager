"""Typed, stable errors exposed by the S04 local API."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CODES = {
    "VALIDATION_ERROR",
    "REVIEW_REQUIRED",
    "RECONCILIATION_CONTRADICTION",
    "NOT_FOUND",
    "CONFLICT",
    "CORRECTION_TARGET_CONFLICT",
    "IDEMPOTENCY_CONFLICT",
    "UNSUPPORTED_CAPABILITY",
    "INSUFFICIENT_EVIDENCE",
    "INTERNAL_ERROR",
}


@dataclass
class ApiServiceError(Exception):
    """An error safe to serialize at the HTTP boundary."""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    status_code: int = 400

    def __post_init__(self):
        super().__init__(self.message)
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown API error code: {self.code}")


def validation(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("VALIDATION_ERROR", message, details, 422)


def not_found(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("NOT_FOUND", message, details, 404)


def conflict(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("CONFLICT", message, details, 409)


def correction_target_conflict(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("CORRECTION_TARGET_CONFLICT", message, details, 409)


def idempotency_conflict(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("IDEMPOTENCY_CONFLICT", message, details, 409)


def review_required(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("REVIEW_REQUIRED", message, details, 409)


def contradiction(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("RECONCILIATION_CONTRADICTION", message, details, 409)


def unsupported(message: str, **details: Any) -> ApiServiceError:
    return ApiServiceError("UNSUPPORTED_CAPABILITY", message, details, 501)
