from pathlib import Path
from contextlib import contextmanager, closing
from contextvars import ContextVar
from datetime import datetime
import hashlib
import json
import os
import sqlite3
from sqlalchemy import create_engine, event, text, select
from sqlalchemy.orm import sessionmaker
from src.models.entities import Base, Account
from src.db.s10_extension import migrate_s10_sqlite
from src.db.rd_extension import RD_EXTENSION_VERSION, migrate_rd_sqlite


class Database:
    SCHEMA_VERSION = 14

    def __init__(self, path, *, migration_hook=None):
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.engine = create_engine("sqlite:///" + path.as_posix(), connect_args={"timeout": 30})

        @event.listens_for(self.engine, "connect")
        def configure(dbapi_connection, _):
            dbapi_connection.execute("PRAGMA foreign_keys=ON")
            dbapi_connection.execute("PRAGMA journal_mode=WAL")
            dbapi_connection.execute("PRAGMA busy_timeout=30000")

        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self._active_session = ContextVar(f"pwm_session_{id(self)}", default=None)
        self._migration_hook = migration_hook
        try:
            self.migrate()
        except Exception:
            # A failed/interrupted constructor must not leave a pooled SQLite
            # handle behind. On Windows that handle would block verified
            # rollback or a clean migration restart for the same database.
            self.engine.dispose()
            raise

    def migrate(self):
        source_version = 0
        s10_extension_missing = False
        rd_extension_missing = False
        rd_extension_version = 0
        if self.path.exists() and self.path.stat().st_size:
            with closing(sqlite3.connect(self.path)) as source:
                integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise RuntimeError(f"核心数据库完整性检查失败，已停止升级：{integrity}")
                exists = source.execute("SELECT name FROM sqlite_master WHERE name='schema_migrations'").fetchone()
                source_version = source.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0] if exists else 0
                s10_extension_missing = source.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='s10_extension_migrations'").fetchone() is None
                rd_extension_missing = source.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='rd_extension_migrations'").fetchone() is None
                if not rd_extension_missing:
                    rd_extension_version = source.execute(
                        "SELECT COALESCE(MAX(version),0) FROM rd_extension_migrations"
                    ).fetchone()[0]
                if source_version > self.SCHEMA_VERSION:
                    raise RuntimeError("数据库版本高于程序版本，请升级程序；现有数据库未被修改")
                if (source_version < self.SCHEMA_VERSION or s10_extension_missing
                        or rd_extension_version < RD_EXTENSION_VERSION):
                    folder = self.path.parent / "backups"
                    folder.mkdir(exist_ok=True)
                    backup = folder / f"{self.path.stem}-v{source_version}-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3"
                    with closing(sqlite3.connect(backup)) as target:
                        source.backup(target)
                        backup_integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
                    if backup_integrity != "ok":
                        raise RuntimeError("迁移前备份完整性检查失败，已停止升级")
                    digest = hashlib.sha256()
                    with backup.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    manifest = {
                        "created_at": datetime.now().astimezone().isoformat(),
                        "source_database": str(self.path),
                        "source_schema_version": source_version,
                        "target_schema_version": self.SCHEMA_VERSION,
                        "target_s10_extension_version": 1,
                        "target_rd_extension_version": RD_EXTENSION_VERSION,
                        "backup_database": str(backup),
                        "backup_sha256": digest.hexdigest().upper(),
                        "integrity_check": backup_integrity,
                    }
                    backup.with_suffix(backup.suffix + ".json").write_text(
                        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
        with self.engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)"))
            version = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).scalar()
            if version > self.SCHEMA_VERSION:
                raise RuntimeError("数据库版本高于程序版本，请升级程序")
            if version < 1:
                Base.metadata.create_all(conn)
                conn.execute(text("INSERT INTO schema_migrations VALUES (1)"))
            if version < 2:
                columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(accounts)")}
                for column, default in [("institution_type", "待分类"), ("account_type", "投资账户"), ("note", "")]:
                    if column not in columns:
                        conn.exec_driver_sql(f"ALTER TABLE accounts ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
                conn.execute(text("UPDATE accounts SET institution_type='理财平台' WHERE platform IN ('蚂蚁财富', '支付宝', '腾讯理财通') AND institution_type='待分类'"))
                conn.execute(text("INSERT INTO schema_migrations VALUES (2)"))
            if version < 3:
                # Liability ledger is independent from assets so balances remain non-negative and auditable.
                Base.metadata.create_all(conn)
                conn.execute(text("INSERT INTO schema_migrations VALUES (3)"))
            if version < 4:
                Base.metadata.create_all(conn)
                # Posted entries are append-only, including direct SQL clients.
                for table in ('journal_entries', 'journal_lines'):
                    for operation in ('UPDATE', 'DELETE'):
                        conn.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'Journal is immutable'); END")
                conn.execute(text("INSERT INTO schema_migrations VALUES (4)"))
            if version < 5:
                Base.metadata.create_all(conn)
                for table in ('core_revisions', 'decision_records', 'decision_events'):
                    for operation in ('UPDATE', 'DELETE'):
                        conn.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'Core history is immutable'); END")
                conn.execute(text("INSERT INTO schema_migrations VALUES (5)"))
            if version < 6:
                columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(liability_accounts)")}
                if "statement_day" not in columns:
                    conn.exec_driver_sql("ALTER TABLE liability_accounts ADD COLUMN statement_day INTEGER")
                Base.metadata.create_all(conn)
                for table in ('market_evidence', 'portfolio_valuations'):
                    for operation in ('UPDATE', 'DELETE'):
                        conn.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'Financial evidence is immutable'); END")
                conn.execute(text("INSERT INTO schema_migrations VALUES (6)"))
            if version < 7:
                # Fund Flow & Relationship Engine: identities, economic groups,
                # receivables/payables and the canonical relation edges.
                columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(accounts)")}
                for column, definition in (
                    ("owner_id", "INTEGER"),
                    ("last4", "TEXT"),
                    ("alias", "TEXT"),
                    ("active", "BOOLEAN NOT NULL DEFAULT 1"),
                ):
                    if column not in columns:
                        conn.exec_driver_sql(f"ALTER TABLE accounts ADD COLUMN {column} {definition}")
                Base.metadata.create_all(conn)
                conn.execute(text("INSERT INTO schema_migrations VALUES (7)"))
            if version < 8:
                # RC2 real-data bus, product identity evidence and explicit
                # reconciliation suspense. These tables are additive so an
                # existing user's ledger and snapshots are never rebuilt.
                Base.metadata.create_all(conn)
                for table in ('instrument_identity_evidence', 'instrument_identity_resolutions'):
                    for operation in ('UPDATE', 'DELETE'):
                        conn.exec_driver_sql(
                            f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN "
                            "SELECT RAISE(ABORT, 'Identity evidence is immutable'); END"
                        )
                conn.execute(text("INSERT INTO schema_migrations VALUES (8)"))
            if version < 9:
                # Scope liability truth through the same economic owner identity
                # used by asset accounts. Existing rows are assigned to the
                # personal ME identity after that identity is ensured below.
                columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(liability_accounts)")}
                if "owner_id" not in columns:
                    conn.exec_driver_sql("ALTER TABLE liability_accounts ADD COLUMN owner_id INTEGER REFERENCES persons(id)")
                conn.execute(text("INSERT INTO schema_migrations VALUES (9)"))
            if version < 10:
                columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(data_source_states)")}
                if "source_quality" not in columns:
                    conn.exec_driver_sql("ALTER TABLE data_source_states ADD COLUMN source_quality TEXT NOT NULL DEFAULT 'UNKNOWN'")
                if "data_observed_at" not in columns:
                    conn.exec_driver_sql("ALTER TABLE data_source_states ADD COLUMN data_observed_at TEXT")
                conn.execute(text("INSERT INTO schema_migrations VALUES (10)"))
            if version < 11:
                # RC4 fixed assets are additive and remain separate from the
                # investable 40/35/15/10 portfolio. Valuations are evidence and
                # therefore append-only.
                Base.metadata.create_all(conn)
                for operation in ('UPDATE', 'DELETE'):
                    conn.exec_driver_sql(
                        f"CREATE TRIGGER IF NOT EXISTS fixed_asset_valuations_no_{operation.lower()} "
                        f"BEFORE {operation} ON fixed_asset_valuations BEGIN "
                        "SELECT RAISE(ABORT, 'Fixed asset valuation evidence is immutable'); END"
                    )
                conn.execute(text("INSERT INTO schema_migrations VALUES (11)"))
            if version < 12:
                # V2.2 adds only append-only user evidence and correction
                # proposals/events. Existing transaction and journal rows are
                # never rewritten by this migration.
                Base.metadata.create_all(conn)
                for table in ('portfolio_snapshot_evidence', 'correction_proposals',
                              'correction_events', 'correction_memory'):
                    for operation in ('UPDATE', 'DELETE'):
                        conn.exec_driver_sql(
                            f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN "
                            "SELECT RAISE(ABORT, 'V2.2 evidence and correction history are immutable'); END"
                        )
                conn.execute(text("INSERT INTO schema_migrations VALUES (12)"))
            if version < 13:
                # S02-R1 adds source evidence, point-in-time anchors and a
                # lossless snapshot-source contract. Existing facts are never
                # rewritten; all new evidence tables are append-only.
                if self._migration_hook is not None:
                    self._migration_hook(13, conn)
                columns = {row[1] for row in conn.exec_driver_sql(
                    "PRAGMA table_info(portfolio_snapshot_evidence)")}
                for column, definition in (
                    ("source_schema_version", "TEXT NOT NULL DEFAULT '1.0'"),
                    ("source_file_sha256", "TEXT NOT NULL DEFAULT ''"),
                    ("source_reference", "TEXT NOT NULL DEFAULT ''"),
                    ("original_payload_json", "TEXT NOT NULL DEFAULT '{}'"),
                ):
                    if column not in columns:
                        conn.exec_driver_sql(
                            f"ALTER TABLE portfolio_snapshot_evidence ADD COLUMN {column} {definition}"
                        )
                Base.metadata.create_all(conn)
                for table in (
                    'statement_source_evidence', 'raw_event_evidence',
                    'balance_anchors', 'source_reconciliation_bridges',
                    'portfolio_snapshot_import_events',
                ):
                    for operation in ('UPDATE', 'DELETE'):
                        conn.exec_driver_sql(
                            f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN "
                            "SELECT RAISE(ABORT, 'S02-R1 evidence is immutable'); END"
                        )
                conn.execute(text("INSERT INTO schema_migrations VALUES (13)"))
            if version < 14:
                # S03-R1 separates economic/effective time from the time a fact
                # became known to the system. The legacy occurred_at columns
                # remain for RC4 compatibility but are no longer ambiguous.
                if self._migration_hook is not None:
                    self._migration_hook(14, conn)
                # Schema 12 already protects correction_events from UPDATE.
                # Drop only that guard inside this atomic migration, backfill
                # the new columns, then recreate it before committing.
                conn.exec_driver_sql(
                    "DROP TRIGGER IF EXISTS correction_events_no_update")
                temporal_columns = {
                    "canonical_transactions": (
                        ("effective_at", "TEXT"),
                        ("recorded_at", "TEXT"),
                        ("temporal_quality", "TEXT"),
                    ),
                    "receivable_settlements": (
                        ("effective_at", "TEXT"),
                        ("recorded_at", "TEXT"),
                        ("temporal_quality", "TEXT"),
                    ),
                    "payable_settlements": (
                        ("effective_at", "TEXT"),
                        ("recorded_at", "TEXT"),
                        ("temporal_quality", "TEXT"),
                    ),
                    "correction_events": (
                        ("effective_at", "TEXT"),
                        ("recorded_at", "TEXT"),
                        ("temporal_quality", "TEXT"),
                    ),
                }
                for table, definitions in temporal_columns.items():
                    columns = {row[1] for row in conn.exec_driver_sql(
                        f"PRAGMA table_info({table})")}
                    for column, definition in definitions:
                        if column not in columns:
                            conn.exec_driver_sql(
                                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                            )

                # Existing canonical occurred_at was the economic time and
                # created_at was the narrowest truthful recording boundary.
                conn.exec_driver_sql("""
                    UPDATE canonical_transactions
                       SET effective_at = COALESCE(effective_at, occurred_at),
                           recorded_at = COALESCE(recorded_at, created_at),
                           temporal_quality = COALESCE(
                               temporal_quality, 'MIGRATED_OCCURRED_CREATED')
                """)
                # Settlement economic time is recovered from the linked
                # canonical transaction. This also repairs legacy RC4 reversal
                # rows whose occurred_at accidentally contained recording time.
                for table in ("receivable_settlements", "payable_settlements"):
                    conn.exec_driver_sql(f"""
                        UPDATE {table}
                           SET effective_at = COALESCE(
                                   effective_at,
                                   (SELECT COALESCE(c.effective_at, c.occurred_at)
                                      FROM canonical_transactions c
                                     WHERE c.id = {table}.transaction_id),
                                   occurred_at),
                               recorded_at = COALESCE(recorded_at, created_at),
                               temporal_quality = COALESCE(
                                   temporal_quality, 'MIGRATED_CANONICAL_EFFECTIVE')
                    """)
                # Historical correction lifecycle rows always retain their
                # truthful created/recorded time. Economic time is backfilled
                # only when the proposal has a linked canonical transaction;
                # otherwise it stays unknown rather than being fabricated.
                conn.exec_driver_sql("""
                    UPDATE correction_events
                       SET recorded_at = COALESCE(recorded_at, created_at),
                           effective_at = COALESCE(
                               effective_at,
                               (SELECT COALESCE(c.effective_at, c.occurred_at)
                                  FROM correction_proposals p
                                  JOIN canonical_transactions c
                                    ON c.id = p.transaction_id
                                 WHERE p.id = correction_events.proposal_id))
                """)
                conn.exec_driver_sql("""
                    UPDATE correction_events
                       SET temporal_quality = COALESCE(
                           temporal_quality,
                           CASE WHEN effective_at IS NULL
                                THEN 'LEGACY_RECORDED_ONLY'
                                ELSE 'MIGRATED_PROPOSAL_EFFECTIVE' END)
                """)

                # Settlement and correction history are append-only at the
                # database boundary. Direct SQL cannot weaken the service rule.
                for table in ("receivable_settlements", "payable_settlements"):
                    for operation in ("UPDATE", "DELETE"):
                        conn.exec_driver_sql(
                            f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} "
                            f"BEFORE {operation} ON {table} BEGIN "
                            "SELECT RAISE(ABORT, 'Bitemporal settlement history is immutable'); END"
                        )
                conn.exec_driver_sql(
                    "CREATE TRIGGER IF NOT EXISTS correction_events_no_update "
                    "BEFORE UPDATE ON correction_events BEGIN "
                    "SELECT RAISE(ABORT, 'V2.2 evidence and correction history are immutable'); END"
                )
                for table in ("canonical_transactions", "receivable_settlements",
                              "payable_settlements"):
                    conn.exec_driver_sql(
                        f"CREATE TRIGGER IF NOT EXISTS {table}_require_temporal_insert "
                        f"BEFORE INSERT ON {table} "
                        "WHEN NEW.effective_at IS NULL OR NEW.effective_at = '' "
                        "OR NEW.recorded_at IS NULL OR NEW.recorded_at = '' "
                        "BEGIN SELECT RAISE(ABORT, 'Explicit effective_at and recorded_at required'); END"
                    )
                conn.exec_driver_sql(
                    "CREATE TRIGGER IF NOT EXISTS correction_events_require_recorded_insert "
                    "BEFORE INSERT ON correction_events "
                    "WHEN NEW.recorded_at IS NULL OR NEW.recorded_at = '' "
                    "BEGIN SELECT RAISE(ABORT, 'Explicit correction recorded_at required'); END"
                )
                conn.execute(text("INSERT INTO schema_migrations VALUES (14)"))
            migrated_version = conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).scalar()
            if migrated_version != self.SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库迁移未达到目标版本：{migrated_version} != {self.SCHEMA_VERSION}"
                )
            # S10 adds operational planning/evidence tables without changing
            # frozen financial Schema 14 or rewriting historical facts.
            migrate_s10_sqlite(conn)
            migrate_rd_sqlite(conn)
            integrity = conn.exec_driver_sql("PRAGMA integrity_check").scalar()
            if integrity != "ok":
                raise RuntimeError(f"数据库迁移后完整性检查失败：{integrity}")
        with self.session() as session:
            from src.models.entities import Person
            me = session.scalar(select(Person).where(Person.scope == "personal", Person.code == "ME"))
            if not me:
                me = Person(scope="personal", code="ME", display_name="我", kind="ME")
                session.add(me)
                session.flush()
            if not session.scalar(select(Account.id)):
                session.add(Account(name="我的财富账户", platform="蚂蚁财富", institution_type="理财平台", owner_id=me.id))
            else:
                session.query(Account).filter(Account.owner_id.is_(None)).update({"owner_id": me.id})
            from src.models.entities import LiabilityAccount
            session.query(LiabilityAccount).filter(LiabilityAccount.owner_id.is_(None)).update({"owner_id": me.id})

    @contextmanager
    def session(self):
        active = self._active_session.get()
        if active is not None:
            yield active
            return
        with self.sessions.begin() as session:
            token = self._active_session.set(session)
            try:
                yield session
            finally:
                self._active_session.reset(token)

    @contextmanager
    def atomic(self):
        """One SQLite write transaction shared by every nested service call."""
        active = self._active_session.get()
        if active is not None:
            yield active
            return
        session = self.sessions()
        token = self._active_session.set(session)
        session.info["pwm_atomic"] = True
        try:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            self._active_session.reset(token)
            session.close()

    def restore_verified_backup(self, backup_path, expected_sha256, *, confirmed=False):
        """Restore an application-created SQLite backup after explicit confirmation."""
        if not confirmed:
            raise ValueError("explicit confirmation is required to restore a database backup")
        backup = Path(backup_path).resolve()
        if not backup.is_file() or backup.parent != (self.path.parent / "backups").resolve():
            raise ValueError("backup is outside this database's managed backup directory")
        digest = hashlib.sha256(backup.read_bytes()).hexdigest().upper()
        if digest != str(expected_sha256).upper():
            raise ValueError("backup hash mismatch")
        with closing(sqlite3.connect(backup)) as source:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("backup integrity check failed")
        target_path = self.path
        temporary = target_path.with_name(target_path.name + ".restore-tmp")
        # WAL mappings can keep the main database non-replaceable on Windows
        # even after ordinary sessions have closed. Checkpoint before disposing
        # the pool so an explicitly confirmed restore is deterministic.
        with closing(sqlite3.connect(target_path)) as current:
            current.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.engine.dispose()
        with closing(sqlite3.connect(backup)) as source, closing(sqlite3.connect(temporary)) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("restored temporary database failed integrity check")
        try:
            os.replace(temporary, target_path)
        except PermissionError:
            # Some Windows filesystems keep the path non-replaceable after WAL
            # use. SQLite's own backup API can transactionally restore into the
            # existing file without unlinking it; the already verified temp
            # database is the source of that fallback.
            with closing(sqlite3.connect(temporary)) as source, \
                    closing(sqlite3.connect(target_path)) as target:
                source.backup(target)
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("in-place restored database failed integrity check")
            temporary.unlink(missing_ok=True)
        self.__init__(target_path)
