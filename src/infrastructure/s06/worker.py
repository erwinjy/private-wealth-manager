"""Singleton S06 worker; unknown event types fail closed into dead letter."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from uuid import uuid4

from src.infrastructure.s06.database import ServerDatabase
from src.infrastructure.s06.outbox import Outbox
from src.infrastructure.s06.scheduler import SchedulerLocks


def _database_url() -> str:
    path = os.getenv("PWOS_DATABASE_URL_FILE")
    return Path(path).read_text(encoding="utf-8").strip() if path else os.environ["PWOS_DATABASE_URL"]


def run_once(db: ServerDatabase, worker_id: str) -> bool:
    outbox, locks = Outbox(), SchedulerLocks()
    with db.atomic() as session:
        if not locks.acquire(session, "outbox-dispatch", worker_id, lease_seconds=30):
            return False
        item = outbox.claim(session, worker_id, lease_seconds=30)
        if item is None:
            locks.release(session, "outbox-dispatch", worker_id)
            return False
        try:
            payload = json.loads(item.payload_json)
            if item.event_type not in {"OPERATIONAL_PING", "FINANCIAL_MUTATION_COMMITTED"}:
                outbox.fail(item, "UNSUPPORTED_EVENT_TYPE", terminal=True)
                return True
            if not isinstance(payload, dict):
                outbox.fail(item, "INVALID_PAYLOAD", terminal=True)
                return True
            # This stage emits only an operational invalidation signal. The
            # worker never recalculates, rewrites, or enriches financial truth.
            outbox.complete(session, item, "s06-worker")
            return True
        finally:
            locks.release(session, "outbox-dispatch", worker_id)


def worker_pause_marker() -> Path | None:
    raw = os.getenv("PWOS_WORKER_PAUSE_MARKER", "").strip()
    return Path(raw) if raw else None


def main():
    db = ServerDatabase(_database_url(), storage_root=os.getenv("PWOS_STORAGE_ROOT", "/srv/pwos"),
                        require_postgresql=True)
    worker_id = os.getenv("PWOS_WORKER_ID", str(uuid4()))
    pause_marker = worker_pause_marker()
    while True:
        if pause_marker is not None and pause_marker.exists():
            time.sleep(0.25)
            continue
        worked = run_once(db, worker_id)
        time.sleep(0.25 if worked else 2.0)


if __name__ == "__main__":
    main()
