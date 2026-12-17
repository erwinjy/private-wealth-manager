"""Low-cardinality operational metrics and privacy-safe structured events."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from threading import Lock

from .security import redact_mapping


class OperationalMetrics:
    ALLOWED = {
        "api_requests_total", "api_errors_total", "db_failures_total",
        "outbox_pending", "outbox_failures_total", "scheduler_failures_total",
        "backup_success_timestamp", "restore_drill_timestamp",
        "session_failures_total", "version_mismatch_total", "disk_low",
    }

    def __init__(self):
        self._values = Counter()
        self._lock = Lock()

    def set(self, name: str, value: int | float) -> None:
        if name not in self.ALLOWED:
            raise ValueError("unapproved or high-cardinality metric")
        with self._lock:
            self._values[name] = value

    def increment(self, name: str, value: int = 1) -> None:
        if name not in self.ALLOWED:
            raise ValueError("unapproved or high-cardinality metric")
        with self._lock:
            self._values[name] += value

    def render_prometheus(self) -> str:
        with self._lock:
            return "\n".join(f"pwos_{key} {self._values[key]}"
                             for key in sorted(self._values)) + "\n"


def structured_event(*, level: str, component: str, event_code: str,
                     request_id: str, details: dict | None = None) -> str:
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": level, "component": component, "event_code": event_code,
        "request_id": request_id, "details": redact_mapping(details or {}),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)
