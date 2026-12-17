"""S07 ingestion orchestration reusing the existing GeneralLedger."""
from __future__ import annotations

from src.services.general_ledger import GeneralLedger
from .contracts import IngestionEnvelope, IngestionReviewState


class S07IngestionService:
    def __init__(self, db):
        self.db = db
        self.ledger = GeneralLedger(db)

    def ingest(self, envelope: IngestionEnvelope) -> dict:
        state = envelope.review_state
        if state == IngestionReviewState.QUARANTINED:
            return {
                "status": state.value,
                "transaction_id": None,
                "source_id": None,
                "source_identity": envelope.source_identity,
                "economic_fingerprint": envelope.stable_economic_fingerprint,
                "reason": "confidence below automatic-ingestion floor",
            }
        result = self.ledger.ingest(
            envelope.scope,
            envelope.provider,
            envelope.external_id,
            envelope.ledger_event(),
            # A namespaced but unverified reference may create a review-only
            # canonical candidate. GeneralLedger keeps its source status
            # REVIEW_REQUIRED, so it cannot be posted until explicit review.
            envelope.reference,
            reference_verified=envelope.reference_verified,
            recorded_at=envelope.received_at,
            source_payload_hash=envelope.payload_hash,
        )
        return {
            **result,
            "review_state": state.value,
            "source_identity": envelope.source_identity,
            "economic_fingerprint": envelope.stable_economic_fingerprint,
            "auto_posted": False,
        }
