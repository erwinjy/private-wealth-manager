"""Read-side application services used by the desktop delivery boundary.

The UI receives detached ORM entities and deterministic service results from
this module.  It does not own SQL queries or financial calculations.
"""

import json

from sqlalchemy import func, select, text

from src.models.entities import (
    Account,
    CanonicalTransaction,
    DataSourceState,
    ImportRecord,
    Instrument,
    JournalEntry,
    MarketEvidence,
    TransactionEvent,
    TransactionSource,
    TruthSuspense,
)
from src.services.ledger import current_holdings, latest_snapshot


class WealthApplicationService:
    def __init__(self, db):
        self._db = db

    def list_accounts(self):
        with self._db.session() as session:
            return session.scalars(select(Account).order_by(Account.id)).all()

    def get_diagnostics(self):
        """Return non-sensitive runtime counters for the local health panel."""
        with self._db.session() as session:
            counts = {
                "transactions": session.scalar(
                    select(func.count()).select_from(CanonicalTransaction)
                ),
                "transaction_sources": session.scalar(
                    select(func.count()).select_from(TransactionSource)
                ),
                "journal_entries": session.scalar(
                    select(func.count()).select_from(JournalEntry)
                ),
                "market_evidence": session.scalar(
                    select(func.count()).select_from(MarketEvidence)
                ),
                "schema_version": session.execute(
                    text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")
                ).scalar(),
            }
            return {key: int(value or 0) for key, value in counts.items()}

    def get_pending_counts(self):
        """Return review-attention counts without exposing finance payloads."""
        with self._db.session() as session:
            suspense = session.scalar(
                select(func.count())
                .select_from(TruthSuspense)
                .where(TruthSuspense.status == "REVIEW_REQUIRED")
            )
            disconnected = session.scalar(
                select(func.count())
                .select_from(DataSourceState)
                .where(DataSourceState.connection_status != "CONNECTED")
            )
            return {
                "suspense": int(suspense or 0),
                "disconnected": int(disconnected or 0),
            }


class PortfolioApplicationService:
    def __init__(self, db):
        self._db = db

    def list_instruments(self):
        with self._db.session() as session:
            return session.scalars(select(Instrument).order_by(Instrument.id)).all()

    def get_holdings_detail(self, account_id, as_of=None):
        with self._db.session() as session:
            holdings, complete = current_holdings(session, account_id, as_of)
            return {"holdings": holdings, "complete": complete, "as_of": as_of}

    def list_transaction_events(self, account_id):
        with self._db.session() as session:
            return session.scalars(
                select(TransactionEvent)
                .where(TransactionEvent.account_id == account_id)
                .order_by(TransactionEvent.occurred_at.desc(), TransactionEvent.id.desc())
            ).all()

    def get_latest_snapshot(self, account_id, as_of=None, source="VERIFIED"):
        with self._db.session() as session:
            return latest_snapshot(session, account_id, as_of, source)


class ImportApplicationService:
    def __init__(self, db):
        self._db = db

    def list_pending(self, account_id):
        with self._db.session() as session:
            return session.scalars(
                select(ImportRecord)
                .where(
                    ImportRecord.account_id == account_id,
                    ImportRecord.status.in_(("PENDING", "RECEIVED", "OCR_FAILED")),
                )
                .order_by(ImportRecord.id)
            ).all()

    def get(self, record_id):
        with self._db.session() as session:
            return session.get(ImportRecord, record_id)

    @staticmethod
    def _is_mobile(record):
        try:
            return json.loads(record.raw_json).get("channel") == "mobile"
        except (TypeError, ValueError):
            return False

    def count_mobile_pending(self):
        with self._db.session() as session:
            records = session.scalars(
                select(ImportRecord).where(ImportRecord.status == "RECEIVED")
            ).all()
            return sum(self._is_mobile(record) for record in records)

    def list_mobile_inbox(self, statuses):
        """Return presentation-ready metadata, never imported image contents."""
        allowed = tuple(statuses)
        if not allowed:
            return []
        with self._db.session() as session:
            records = session.scalars(
                select(ImportRecord)
                .where(ImportRecord.status.in_(allowed))
                .order_by(ImportRecord.id.desc())
            ).all()
            result = []
            for record in records:
                try:
                    payload = json.loads(record.raw_json)
                except (TypeError, ValueError):
                    continue
                if payload.get("channel") != "mobile":
                    continue
                account = session.get(Account, record.account_id)
                suggested_date = payload.get("suggested_date")
                if account is None or not suggested_date:
                    continue
                result.append(
                    {
                        "record_id": record.id,
                        "account_id": record.account_id,
                        "account_label": f"{account.platform} · {account.name}",
                        "suggested_date": str(suggested_date),
                        "received_at": record.parsed_at,
                        "status": record.status,
                        "source_ref": record.source_path_or_hash[:12],
                    }
                )
            return result


class TransactionApplicationService:
    def __init__(self, db):
        self._db = db

    def list_all_with_sources(self):
        """Return canonical events with their evidence and immutable journal."""
        with self._db.session() as session:
            transactions = session.scalars(
                select(CanonicalTransaction).order_by(
                    CanonicalTransaction.occurred_at.desc(),
                    CanonicalTransaction.id.desc(),
                )
            ).all()
            result = []
            for transaction in transactions:
                sources = session.scalars(
                    select(TransactionSource)
                    .where(TransactionSource.transaction_id == transaction.id)
                    .order_by(TransactionSource.id)
                ).all()
                journal = session.scalar(
                    select(JournalEntry).where(
                        JournalEntry.transaction_id == transaction.id
                    )
                )
                result.append((transaction, sources, journal))
            return result


class ApplicationServices:
    """Composition root for desktop application query services."""

    def __init__(self, db):
        self.wealth = WealthApplicationService(db)
        self.portfolio = PortfolioApplicationService(db)
        self.imports = ImportApplicationService(db)
        self.transactions = TransactionApplicationService(db)
