"""Portable server database boundary for SQLite review and PostgreSQL NAS mode."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.infrastructure.s06.models import S06Base
from src.models.entities import Base


class DatabaseConfigurationError(RuntimeError):
    pass


class ServerDatabase:
    CORE_SCHEMA_VERSION = 14
    INFRASTRUCTURE_REVISION = "s06_0001"

    def __init__(self, url: str, *, storage_root: str | Path,
                 require_postgresql: bool = False):
        if not url or "://" not in url:
            raise DatabaseConfigurationError("an explicit SQLAlchemy database URL is required")
        if require_postgresql and not url.startswith(("postgresql://", "postgresql+psycopg://")):
            raise DatabaseConfigurationError("NAS mode requires PostgreSQL")
        self.url = url
        self.storage_root = Path(storage_root).resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
        kwargs = {"pool_pre_ping": True}
        if url in {"sqlite://", "sqlite:///:memory:", "sqlite+pysqlite:///:memory:"}:
            kwargs.update({"connect_args": {"check_same_thread": False},
                           "poolclass": StaticPool})
        self.engine = create_engine(url, **kwargs)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA foreign_keys=ON")
                finally:
                    cursor.close()
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self._active = ContextVar(f"s06_session_{id(self)}", default=None)

    @property
    def dialect(self) -> str:
        return self.engine.dialect.name

    @contextmanager
    def session(self):
        active = self._active.get()
        if active is not None:
            yield active
            return
        with self.sessions.begin() as session:
            token = self._active.set(session)
            try:
                yield session
            finally:
                self._active.reset(token)

    @contextmanager
    def atomic(self):
        active = self._active.get()
        if active is not None:
            yield active
            return
        session = self.sessions()
        token = self._active.set(session)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            self._active.reset(token)
            session.close()

    def create_review_schema(self) -> None:
        """Test-only schema bootstrap; production must use Alembic."""
        from src.infrastructure.s06 import password_models  # noqa: F401
        Base.metadata.create_all(self.engine)
        S06Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            if self.dialect == "sqlite":
                connection.execute(text(
                    "CREATE TABLE IF NOT EXISTS alembic_version "
                    "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
                connection.execute(text("DELETE FROM alembic_version"))
                connection.execute(text(
                    "INSERT INTO alembic_version(version_num) VALUES (:revision)"),
                    {"revision": self.INFRASTRUCTURE_REVISION})

    def readiness(self) -> dict:
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
                tables = set(inspect(connection).get_table_names())
                revision = connection.execute(text(
                    "SELECT version_num FROM alembic_version LIMIT 1")).scalar_one_or_none()
            required = {"server_users", "authorized_devices", "server_sessions",
                        "household_scope_bindings", "transactional_outbox",
                        "scheduler_leases"}
            missing = sorted(required - tables)
            # S10 is an additive operational revision; the S06 foundation and
            # financial Schema 14 remain valid and readable in both revisions.
            supported = {self.INFRASTRUCTURE_REVISION, "s10_0002"}
            if revision == "s10_0002":
                missing.extend(sorted({"household_relationship_evidence",
                                       "planning_goal_evidence",
                                       "budget_assumption_evidence",
                                       "insurance_policy_evidence", "attention_actions"}
                                      - tables))
            ready = revision in supported and not missing
            return {"live": True, "ready": ready, "dialect": self.dialect,
                    "core_schema": self.CORE_SCHEMA_VERSION,
                    "infrastructure_revision": revision, "missing_tables": missing}
        except Exception as exc:
            return {"live": True, "ready": False, "dialect": self.dialect,
                    "error_code": "DATABASE_NOT_READY",
                    "exception": type(exc).__name__}
