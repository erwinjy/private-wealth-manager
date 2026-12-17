"""Decimal-safe response serialization for the S04 boundary."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any


def serialize(value: Any) -> Any:
    """Convert core values to JSON-safe values without binary floats.

    Decimal values are deliberately represented as strings.  This keeps the
    canonical amount exact across clients and prevents a JSON consumer from
    silently changing accounting values into IEEE-754 numbers.
    """
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return serialize(asdict(value))
    if isinstance(value, dict):
        return {str(key): serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serialize(item) for item in value]
    return value


def canonical_request_hash(value: Any) -> str:
    import hashlib
    import json

    payload = json.dumps(serialize(value), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest().upper()
