"""Confirmed statement ingestion into immutable source/raw-event evidence."""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
from pathlib import Path

from sqlalchemy import func, select

from src.importers.statement_adapters import ParsedSourceRecord, parse_statement_pdf
from src.models.entities import (
    AuditLog, BalanceAnchor, CanonicalTransaction, JournalEntry, RawEventEvidence,
    StatementSourceEvidence, TransactionGroup, FundFlowRelation,
)
from src.services.evidence import BalanceAnchorService
from src.services.general_ledger import GeneralLedger, canonical_json
from src.services.s07.contracts import IngestionEnvelope
from src.services.s07.ingestion import S07IngestionService


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class StatementIngestionService:
    def __init__(self, db):
        self.db = db
        self.ledger = GeneralLedger(db)
        self.s07 = S07IngestionService(db)
        self.anchors = BalanceAnchorService(db)

    def preview(self, path, *, source_id="LOCAL_SOURCE", account_alias="", adapter_hint=None):
        parsed = parse_statement_pdf(path, account_alias=account_alias, adapter_hint=adapter_hint)
        return {
            "source_id": source_id, "source_file_sha256": file_sha256(path),
            "filename": Path(path).name, "adapter": parsed.adapter,
            "adapter_version": parsed.adapter_version, "provider": parsed.provider,
            "account_alias": parsed.account_alias, "page_count": parsed.page_count,
            "record_count": len(parsed.records), "confidence": parsed.confidence,
            "status": parsed.status, "diagnostics": list(parsed.diagnostics),
            "balance_anchor_count": len(parsed.balance_anchors),
        }

    def import_file(self, path, *, source_id="LOCAL_SOURCE", account_alias="",
                    adapter_hint=None, scope="personal", confirmed=False):
        if not confirmed:
            raise ValueError("statement preview and explicit confirmation are required")
        parsed = parse_statement_pdf(path, account_alias=account_alias, adapter_hint=adapter_hint)
        digest = file_sha256(path)
        with self.db.atomic():
            with self.db.session() as session:
                source = session.scalar(select(StatementSourceEvidence).where(
                    StatementSourceEvidence.scope == scope,
                    StatementSourceEvidence.source_file_sha256 == digest))
                if source:
                    if (source.adapter != parsed.adapter or source.account_alias != parsed.account_alias or
                            source.source_id != source_id):
                        raise ValueError("source file identity reused with conflicting metadata")
                    counts = self._counts(session, source.id)
                    return {"source_evidence_id": source.id, "duplicate": True,
                            "status": source.status, **counts}
                source = StatementSourceEvidence(
                    scope=scope, source_id=source_id, original_filename=Path(path).name,
                    provider=parsed.provider, source_type=parsed.source_type,
                    account_alias=parsed.account_alias, source_file_sha256=digest,
                    adapter=parsed.adapter, adapter_version=parsed.adapter_version,
                    page_count=parsed.page_count, parsing_confidence=parsed.confidence,
                    status=parsed.status)
                session.add(source); session.flush()
                source_evidence_id = source.id
                source_received_at = source.ingestion_timestamp

            for record in parsed.records:
                self._persist_record(source_evidence_id, source_id, digest, parsed, record,
                                     scope, received_at=source_received_at)

            for anchor in parsed.balance_anchors:
                self.anchors.add(
                    **anchor, scope=scope, source=source_id, source_hash=digest,
                    confirmed=True)

            with self.db.session() as session:
                session.add(AuditLog(action="IMPORT_STATEMENT_SOURCE", payload=canonical_json({
                    "source_evidence_id": source_evidence_id, "source_id": source_id,
                    "source_file_sha256": digest, "adapter": parsed.adapter,
                    "record_count": len(parsed.records), "status": parsed.status,
                })))
                counts = self._counts(session, source_evidence_id)
        return {"source_evidence_id": source_evidence_id, "duplicate": False,
                "status": parsed.status, **counts}

    @staticmethod
    def normalization_envelope(source_id, digest, parsed, record, scope, *, received_at):
        """Bridge immutable statement evidence to the shared S07 contract.

        This projection never replaces the file hash, raw locator, raw text, or
        original-source nature stored by the evidence tables.
        """
        confidence = Decimal(record.confidence)
        reference_verified = (
            confidence >= Decimal("0.95") and record.status != "REVIEW_REQUIRED"
        )
        return IngestionEnvelope(
            scope=scope,
            provider=parsed.provider,
            source_kind="statement",
            external_id=f"{digest}:{record.record_key}",
            payload_hash=record.raw_text_hash,
            received_at=received_at,
            observed_at=record.transaction_datetime,
            effective_at=record.transaction_datetime,
            event_type=record.event_type,
            amount=record.amount,
            currency=record.currency,
            merchant=record.merchant or "UNKNOWN",
            confidence=confidence,
            # A deterministic namespaced identity is retained even when the
            # interpretation still requires review. GeneralLedger then keeps
            # the source/canonical candidate REVIEW_REQUIRED and unpostable.
            # Truly low-confidence rows are stopped earlier by QUARANTINED.
            reference=f"raw:{digest}:{record.canonical_key or record.record_key}",
            reference_verified=reference_verified,
            account_hint=record.account_alias,
            raw_locator=f"page:{record.page}:item:{record.item_index}",
            metadata={"source_id": source_id, "adapter": parsed.adapter,
                      "adapter_version": parsed.adapter_version},
        )

    def _persist_record(self, source_evidence_id, source_id, digest, parsed, record, scope,
                        *, received_at):
        transaction_id = None
        # A zero-value source line is retained as evidence but cannot create an
        # economic event. Unknown positive lines create an UNCLASSIFIED review
        # item and can never be posted by the accounting rule table.
        if record.amount > 0:
            envelope = self.normalization_envelope(
                source_id, digest, parsed, record, scope, received_at=received_at)
            result = self.s07.ingest(envelope)
            transaction_id = result["transaction_id"]
        locator = {
            "page": record.page, "item_index": record.item_index,
            "adapter": parsed.adapter, "adapter_version": parsed.adapter_version,
            "raw_text_hash": record.raw_text_hash,
        }
        with self.db.session() as session:
            raw = RawEventEvidence(
                source_evidence_id=source_evidence_id, source_id=source_id,
                source_file_sha256=digest, record_key=record.record_key,
                source_locator=canonical_json(locator), raw_text_hash=record.raw_text_hash,
                original_source_text=record.original_source_text,
                original_source_nature=record.original_source_nature,
                transaction_datetime=record.transaction_datetime, amount=record.amount,
                currency=record.currency, account_alias=record.account_alias,
                source_transaction_type=record.source_transaction_type,
                confidence=record.confidence, canonical_transaction_id=transaction_id,
                status=record.status)
            session.add(raw); session.flush()
            if transaction_id is not None:
                group_key = f"RAW_EVENT:{raw.id}"
                group = TransactionGroup(
                    scope=scope, group_key=group_key, event_type=record.event_type,
                    original_amount=record.amount, currency=record.currency,
                    status="CANDIDATE_REVIEW", description="statement raw-event group")
                session.add(group); session.flush()
                session.add(FundFlowRelation(
                    transaction_id=transaction_id, group_id=group.id,
                    relation_type="SOURCE_RECORD", amount=record.amount,
                    currency=record.currency, confidence=record.confidence,
                    status="REVIEW_REQUIRED" if record.status == "REVIEW_REQUIRED" else "PARSED",
                    metadata_json=canonical_json({"raw_event_id": raw.id})))

    def import_human_reviewed(self, source_evidence_id, records, *, reviewer,
                              scope="personal", confirmed=False):
        if not confirmed or not str(reviewer).strip():
            raise ValueError("human-reviewed extraction requires reviewer and explicit confirmation")
        with self.db.atomic():
            with self.db.session() as session:
                source = session.get(StatementSourceEvidence, source_evidence_id)
                if not source or source.scope != scope or source.status != "REVIEW_REQUIRED":
                    raise ValueError("source is not an eligible review-required scan")
            for index, item in enumerate(records, 1):
                required = {"page", "transaction_datetime", "amount", "currency",
                            "source_transaction_type", "original_source_nature", "original_source_text"}
                if required - set(item):
                    raise ValueError("reviewed extraction is missing required fields")
                if isinstance(item["amount"], float):
                    raise ValueError("reviewed financial values must not use float")
                record = ParsedSourceRecord(
                    record_key=str(item.get("record_key") or f"human:{index}"),
                    page=int(item["page"]), item_index=int(item.get("item_index", index)),
                    transaction_datetime=str(item["transaction_datetime"]),
                    amount=Decimal(item["amount"]), currency=str(item["currency"]),
                    account_alias=source.account_alias,
                    source_transaction_type=str(item["source_transaction_type"]),
                    original_source_nature=str(item["original_source_nature"]),
                    original_source_text=str(item["original_source_text"]),
                    confidence=Decimal(str(item.get("confidence", "1"))),
                    event_type=str(item.get("event_type", "UNCLASSIFIED")),
                    merchant=str(item.get("merchant", "待核对")), status="HUMAN_CONFIRMED")
                parsed = type("Reviewed", (), {"provider": source.provider,
                    "adapter": source.adapter, "adapter_version": source.adapter_version})
                with self.db.session() as session:
                    old = session.scalar(select(RawEventEvidence).where(
                        RawEventEvidence.source_evidence_id == source.id,
                        RawEventEvidence.record_key == record.record_key))
                    if old:
                        continue
                self._persist_record(source.id, source.source_id, source.source_file_sha256,
                                     parsed, record, scope,
                                     received_at=source.ingestion_timestamp)
            with self.db.session() as session:
                session.add(AuditLog(action="CONFIRM_SCAN_EXTRACTION", payload=canonical_json({
                    "source_evidence_id": source.id, "reviewer": str(reviewer),
                    "record_count": len(records),
                })))
                return self._counts(session, source.id)

    def trace(self, raw_event_id):
        """Reverse locator from ledger/group/canonical fact to the original file row."""
        with self.db.session() as session:
            raw = session.get(RawEventEvidence, int(raw_event_id))
            if not raw:
                raise ValueError("raw event was not found")
            source = session.get(StatementSourceEvidence, raw.source_evidence_id)
            relation = session.scalar(select(FundFlowRelation).where(
                FundFlowRelation.transaction_id == raw.canonical_transaction_id,
                FundFlowRelation.metadata_json == canonical_json({"raw_event_id": raw.id})))
            entry = (session.scalar(select(JournalEntry).where(
                JournalEntry.transaction_id == raw.canonical_transaction_id))
                if raw.canonical_transaction_id else None)
            return {
                "source_evidence_id": source.id, "source_id": raw.source_id,
                "source_file_sha256": raw.source_file_sha256,
                "source_reference": source.original_filename,
                "source_locator": json.loads(raw.source_locator),
                "raw_event_id": raw.id,
                "canonical_transaction_id": raw.canonical_transaction_id,
                "transaction_group_id": relation.group_id if relation else None,
                "ledger_entry_id": entry.id if entry else None,
                "status": raw.status,
            }

    @staticmethod
    def _counts(session, source_evidence_id):
        raw_count = session.scalar(select(func.count(RawEventEvidence.id)).where(
            RawEventEvidence.source_evidence_id == source_evidence_id))
        canonical_count = session.scalar(select(func.count(func.distinct(
            RawEventEvidence.canonical_transaction_id))).where(
            RawEventEvidence.source_evidence_id == source_evidence_id))
        ledger_count = session.scalar(select(func.count(JournalEntry.id)).join(
            CanonicalTransaction, JournalEntry.transaction_id == CanonicalTransaction.id).join(
            RawEventEvidence, RawEventEvidence.canonical_transaction_id == CanonicalTransaction.id).where(
            RawEventEvidence.source_evidence_id == source_evidence_id))
        return {"source_event_count": raw_count, "canonical_event_count": canonical_count,
                "ledger_entry_count": ledger_count}
