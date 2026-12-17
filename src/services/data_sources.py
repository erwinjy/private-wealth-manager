"""Unified, non-secret provider runtime state for the RC2 Data Source Center."""
from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from sqlalchemy import select

from src.models.entities import DataSourceState

CONNECTION = {"CONNECTED", "DEGRADED", "DISCONNECTED"}
DATA = {"VERIFIED", "OFFICIAL", "REALTIME", "ESTIMATED", "DELAYED", "STALE", "UNKNOWN"}


def _now():
    return datetime.now(timezone.utc).isoformat()


class DataSourceCenter:
    """Registers live adapters while persisting only safe operational metadata."""

    def __init__(self, db):
        self.db = db
        self._providers = {}

    def register(self, provider, *, config_entry="", coverage=None):
        name = str(getattr(provider, "name", provider.__class__.__name__)).strip().upper()
        if not name:
            raise ValueError("Provider name required")
        cov = tuple(coverage if coverage is not None else getattr(provider, "coverage", ()))
        self._providers[name] = provider
        with self.db.session() as session:
            row = session.get(DataSourceState, name)
            if row is None:
                row = DataSourceState(name=name)
                session.add(row)
            row.coverage_json = json.dumps(sorted(set(map(str, cov))), ensure_ascii=False)
            row.config_entry = str(config_entry or "")
            row.updated_at = _now()
        return name

    @staticmethod
    def _connection(status, facts):
        value = str(status or "").upper()
        if value == "CONNECTED":
            return "CONNECTED"
        if value in {"PARTIAL", "DEGRADED", "STALE"} or facts:
            return "DEGRADED"
        return "DISCONNECTED"

    @staticmethod
    def _data_status(result, as_of=None):
        qualities = set()
        for fact in result.facts:
            status_at = getattr(fact, "status_at", None)
            quality = status_at(as_of or _now()) if callable(status_at) else getattr(fact, "verification_status", "UNKNOWN")
            qualities.add(str(quality).upper())
        if not qualities:
            return "UNKNOWN"
        precedence = ("UNKNOWN", "STALE", "ESTIMATED", "DELAYED", "OFFICIAL", "VERIFIED", "REALTIME")
        return next((value for value in precedence if value in qualities), "UNKNOWN")

    def sync_now(self, name, *args, **kwargs):
        key = str(name).strip().upper()
        provider = self._providers.get(key)
        if provider is None:
            raise ValueError("Provider is not registered in this runtime")
        attempted = _now()
        try:
            runner = getattr(provider, "sync", None) or getattr(provider, "fetch", None)
            if runner is None:
                runner = provider.collect
                if not args and not kwargs:
                    args = (None,)
            result = runner(*args, **kwargs)
            return self.record_result(key, result, attempted_at=attempted)
        except Exception as exc:
            connection, data_status = "DISCONNECTED", "UNKNOWN"
            error = (str(exc) or exc.__class__.__name__)[:500]
        with self.db.session() as session:
            row = session.get(DataSourceState, key)
            if row is None:
                row = DataSourceState(name=key)
                session.add(row)
            row.connection_status = connection
            row.data_status = data_status
            row.last_sync_at = attempted
            if connection == "CONNECTED":
                row.last_success_at = attempted
                row.last_error = ""
            else:
                row.last_error = error
            row.updated_at = _now()
        return self.status(key)

    def record_result(self, name, result, *, attempted_at=None):
        key = str(name).strip().upper()
        attempted = attempted_at or _now()
        connection = self._connection(result.status, result.facts)
        error = "" if connection == "CONNECTED" else str(
            result.reason or "Provider returned no verified data")[:500]
        data_status = self._data_status(result, attempted)
        source_quality = self._data_status(result, min(
            (str(getattr(fact, "retrieved_at", attempted)) for fact in result.facts), default=attempted))
        observed = min((str(getattr(fact, "observed_at", "")) for fact in result.facts
                        if getattr(fact, "observed_at", None)), default=None)
        with self.db.session() as session:
            row = session.get(DataSourceState, key)
            if row is None:
                row = DataSourceState(name=key); session.add(row)
            row.connection_status = connection; row.data_status = data_status
            row.source_quality = source_quality; row.data_observed_at = observed
            row.last_sync_at = attempted
            if connection == "CONNECTED":
                row.last_success_at = attempted; row.last_error = ""
            else:
                row.last_error = error
            row.updated_at = _now()
        return self.status(key)

    def status(self, name, *, as_of=None):
        key = str(name).strip().upper()
        with self.db.session() as session:
            row = session.get(DataSourceState, key)
            if row is None:
                return {"name": key, "connection_status": "DISCONNECTED", "data_status": "UNKNOWN",
                        "last_sync_at": None, "last_success_at": None, "last_error": "Not configured",
                        "coverage": [], "config_entry": ""}
            return self._dict(row, as_of=as_of)

    def statuses(self, *, as_of=None):
        with self.db.session() as session:
            return [self._dict(row, as_of=as_of) for row in session.scalars(select(DataSourceState).order_by(DataSourceState.name))]

    @staticmethod
    def _dict(row, *, as_of=None):
        data_status = row.data_status
        if row.data_observed_at and data_status not in {"UNKNOWN", "MOCK", "STALE"}:
            cutoff = datetime.fromisoformat(as_of) if as_of else datetime.now(timezone.utc)
            observed = datetime.fromisoformat(row.data_observed_at)
            if cutoff.tzinfo is None or observed.tzinfo is None:
                data_status = "UNKNOWN"
            elif cutoff.astimezone(timezone.utc) - observed.astimezone(timezone.utc) > timedelta(days=3):
                data_status = "STALE"
        return {"name": row.name, "connection_status": row.connection_status,
                "data_status": data_status, "source_quality": row.source_quality,
                "data_observed_at": row.data_observed_at, "last_sync_at": row.last_sync_at,
                "last_success_at": row.last_success_at, "last_error": row.last_error,
                "coverage": json.loads(row.coverage_json or "[]"), "config_entry": row.config_entry}
