"""Narrow append-only RD confirmation bridge into the existing audited core.

Only exact, source-posted bank interest income is supported in this revision.
Every other economic interpretation fails closed; this module is not a second
ledger or a substitute for the frozen GeneralLedger ingestion/posting rules.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re

from sqlalchemy import ForeignKey, Text, UniqueConstraint, func, select
from sqlalchemy.orm import Mapped, mapped_column

from src.models.entities import (
    Account, AuditLog, Base, CanonicalTransaction, DecimalText, JournalEntry,
    Person, RDSourceCandidate, RDSourceTimeZoneConfirmation,
    RawEventEvidence, StatementSourceEvidence, TransactionSource, now,
)
from src.real_data.confirmed_import import RDSourceEvidenceImporter
from src.services.general_ledger import GeneralLedger, canonical_json


HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
OPAQUE_SOURCE_TOKEN = re.compile(r"^[A-Za-z0-9:_-]{16,128}$")
RULE = "BANK_INTEREST_INCOME_V1"
RECONCILIATION = "UNIQUE_POSTED_SOURCE_IDENTITY_NO_KNOWN_CORROBORATION"


class RDConfirmedEventBridge(Base):
    """Append-only reverse trace from one core journal to one RD raw source."""
    __tablename__ = "rd_confirmed_event_bridges"
    __table_args__ = (
        UniqueConstraint("scope", "candidate_id"),
        UniqueConstraint("scope", "economic_identity"),
        UniqueConstraint("scope", "idempotency_key"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    candidate_id: Mapped[int] = mapped_column(ForeignKey("rd_source_candidates.id"))
    raw_event_id: Mapped[int] = mapped_column(ForeignKey("raw_event_evidence.id"))
    source_evidence_id: Mapped[int] = mapped_column(ForeignKey("statement_source_evidence.id"))
    transaction_source_id: Mapped[int] = mapped_column(ForeignKey("transaction_sources.id"))
    canonical_transaction_id: Mapped[int] = mapped_column(ForeignKey("canonical_transactions.id"))
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"))
    economic_identity: Mapped[str]
    economic_event_type: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str]
    knowledge_as_of: Mapped[str]
    actor: Mapped[str]
    reason: Mapped[str]
    rule: Mapped[str]
    confidence: Mapped[Decimal] = mapped_column(DecimalText)
    evidence_set_json: Mapped[str] = mapped_column(Text)
    reconciliation_result: Mapped[str]
    idempotency_key: Mapped[str]
    request_sha256: Mapped[str]
    provenance_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(default=now)


def _aware(value: str, name: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{name} must be an aware ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must be an aware ISO timestamp")
    return parsed.astimezone(timezone.utc).isoformat()


class RDConfirmedFactService:
    def __init__(self, db, *, authorized_scope: str):
        if not authorized_scope or not authorized_scope.strip():
            raise ValueError("authorized household scope is required")
        self.db = db
        self.scope = authorized_scope
        self.importer = RDSourceEvidenceImporter(db, authorized_scope=authorized_scope)
        self.ledger = GeneralLedger(db)

    def confirm_bank_interest_income(self, candidate_id: int, *, scope: str,
                                     evidence_set: dict, actor: str, reason: str,
                                     rule: str, recorded_at: str,
                                     knowledge_as_of: str, idempotency_key: str,
                                     explicitly_confirmed: bool) -> dict:
        """Confirm one fully checked bank-interest fact, atomically and once.

        Explicit confirmation is a command input; source-only classification,
        timezone knowledge, or a prior candidate never imply approval alone.
        """
        if not explicitly_confirmed or scope != self.scope:
            raise ValueError("explicit confirmation and household scope required")
        if rule != RULE or not actor.strip() or not reason.strip():
            raise ValueError("actor, reason and supported economic rule required")
        if not isinstance(idempotency_key, str) or len(idempotency_key.strip()) < 12:
            raise ValueError("stable idempotency key required")
        recorded = _aware(recorded_at, "recorded_at")
        known = _aware(knowledge_as_of, "knowledge_as_of")
        if known != recorded:
            raise ValueError("confirmation knowledge time must equal recording time")
        if not isinstance(evidence_set, dict):
            raise ValueError("explicit evidence set required")
        request = {"candidate_id": candidate_id, "scope": scope,
                   "evidence_set": evidence_set, "actor": actor, "reason": reason,
                   "rule": rule, "recorded_at": recorded,
                   "knowledge_as_of": known, "idempotency_key": idempotency_key}
        request_sha = hashlib.sha256(canonical_json(request).encode()).hexdigest().upper()
        with self.db.atomic():
            with self.db.session() as session:
                prior_key = session.scalar(select(RDConfirmedEventBridge).where(
                    RDConfirmedEventBridge.scope == scope,
                    RDConfirmedEventBridge.idempotency_key == idempotency_key))
                if prior_key is not None:
                    if prior_key.request_sha256 != request_sha:
                        raise ValueError("IDEMPOTENCY_CONFLICT")
                    return {"status": "IDEMPOTENT_REPLAY", "bridge_id": prior_key.id,
                            "transaction_id": prior_key.canonical_transaction_id,
                            "journal_entry_id": prior_key.journal_entry_id}
                candidate = session.get(RDSourceCandidate, candidate_id)
                if candidate is None or candidate.scope != scope:
                    raise ValueError("candidate missing or cross-household")
                if session.scalar(select(RDConfirmedEventBridge.id).where(
                        RDConfirmedEventBridge.scope == scope,
                        RDConfirmedEventBridge.candidate_id == candidate_id)) is not None:
                    raise ValueError("candidate already confirmed under a different key")
                raw = session.get(RawEventEvidence, candidate.raw_event_id)
                source = session.get(StatementSourceEvidence, raw.source_evidence_id)
                account = session.get(Account, candidate.source_account_id)
                owner = session.get(Person, account.owner_id) if account else None
                if (source is None or source.scope != scope or
                        source.source_file_sha256 != raw.source_file_sha256 or
                        account is None or owner is None or owner.scope != scope or
                        owner.kind != "HOUSEHOLD" or account.account_type != "BANK_CASH"):
                    raise ValueError("source/account provenance or household mismatch")
                if (candidate.economic_classification != "INTEREST" or
                        candidate.reconciliation_state != "TIME_PRECISION_REVIEW_REQUIRED" or
                        candidate.date_precision != "SECOND_LOCAL_UNZONED" or
                        candidate.source_direction != "INFLOW" or
                        not candidate.source_system.startswith("BANK_") or
                        candidate.amount <= 0 or candidate.currency != account.currency or
                        candidate.extraction_confidence < Decimal("0.95") or
                        not OPAQUE_SOURCE_TOKEN.fullmatch(candidate.hashed_external_id)):
                    raise ValueError("bank-interest source does not meet narrow confirmation rule")
                original = json.loads(raw.original_source_text)
                provenance = json.loads(candidate.provenance_json)
                if (original.get("category_raw") != "利息" or
                        original.get("direction") != "INFLOW" or
                        original.get("status") != "POSTED" or
                        str(original.get("review_required", "")).lower() in {"true", "yes", "1"} or
                        not original.get("description") or
                        provenance.get("relation_flags") or
                        not HEX64.fullmatch(provenance.get("original_source_file_sha256", ""))):
                    raise ValueError("source review, relation, or original provenance unresolved")
                shared_count = session.scalar(select(func.count(RDSourceCandidate.id)).where(
                    RDSourceCandidate.scope == scope,
                    RDSourceCandidate.hashed_external_id == candidate.hashed_external_id))
                if shared_count != 1:
                    raise ValueError("economic source identity is not unique")
                confirmation = session.scalar(select(RDSourceTimeZoneConfirmation).where(
                    RDSourceTimeZoneConfirmation.scope == scope,
                    RDSourceTimeZoneConfirmation.source_file_sha256 == source.source_file_sha256))
                if confirmation is None:
                    raise ValueError("timezone knowledge missing")
                expected_evidence = {"source_evidence_id": source.id,
                                     "raw_event_ids": [raw.id],
                                     "timezone_confirmation_id": confirmation.id,
                                     "confirmation_reference": evidence_set.get(
                                         "confirmation_reference")}
                if (not isinstance(evidence_set.get("confirmation_reference"), str) or
                        not evidence_set["confirmation_reference"].strip() or
                        evidence_set != expected_evidence):
                    raise ValueError("evidence set does not match immutable source")
                effective = self.importer.resolve_local_candidate_time(
                    candidate_id, knowledge_as_of=known)
                if effective is None:
                    raise ValueError("effective time not established at knowledge cutoff")
                economic_identity = "rd:bank-interest:" + hashlib.sha256(
                    (scope + ":" + candidate.hashed_external_id).encode()).hexdigest()
                event = {"event_type": "INCOME", "amount": str(candidate.amount),
                         "currency": candidate.currency, "occurred_at": effective,
                         "merchant": "BANK_INTEREST"}
                ingested = self.ledger.ingest(
                    scope, "RD_SANITIZED_BANK_INTEREST",
                    "raw:" + str(raw.id) + ":" + candidate.source_row_fingerprint,
                    event, shared_reference=economic_identity,
                    reference_verified=True, recorded_at=recorded,
                    source_payload_hash=raw.raw_text_hash.lower())
                if ingested["status"] != "LINKED" or ingested["transaction_id"] is None:
                    raise ValueError("frozen core ingestion did not confirm source link")
                entry_id = self.ledger.post(
                    ingested["transaction_id"], f"ASSET:{account.id}",
                    "INCOME:bank-interest", confirmed=True, recorded_at=recorded)
                bridge = RDConfirmedEventBridge(
                    scope=scope, candidate_id=candidate.id, raw_event_id=raw.id,
                    source_evidence_id=source.id,
                    transaction_source_id=ingested["source_id"],
                    canonical_transaction_id=ingested["transaction_id"],
                    journal_entry_id=entry_id, economic_identity=economic_identity,
                    economic_event_type="INCOME", effective_at=effective,
                    recorded_at=recorded, knowledge_as_of=known,
                    actor=actor, reason=reason, rule=rule,
                    confidence=min(candidate.extraction_confidence, raw.confidence,
                                   source.parsing_confidence),
                    evidence_set_json=canonical_json(evidence_set),
                    reconciliation_result=RECONCILIATION,
                    idempotency_key=idempotency_key, request_sha256=request_sha,
                    provenance_json=canonical_json({
                        "source_file_sha256": source.source_file_sha256,
                        "original_source_file_sha256": provenance["original_source_file_sha256"],
                        "raw_text_hash": raw.raw_text_hash,
                        "source_row_fingerprint": candidate.source_row_fingerprint,
                        "balance_anchor_verified": False}))
                session.add(bridge)
                session.flush()
                session.add(AuditLog(action="RD_CONFIRMED_FACT_BRIDGE", payload=canonical_json({
                    "bridge_id": bridge.id, "candidate_id": candidate.id,
                    "transaction_id": ingested["transaction_id"],
                    "journal_entry_id": entry_id, "rule": rule,
                    "actor": actor, "recorded_at": recorded})))
                return {"status": "CONFIRMED_AND_POSTED", "bridge_id": bridge.id,
                        "transaction_id": ingested["transaction_id"],
                        "journal_entry_id": entry_id}
