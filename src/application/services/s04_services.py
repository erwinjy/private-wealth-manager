"""Application-service boundary for S04.

This module is the only layer used by the FastAPI routes.  It delegates all
financial calculations and mutations to the frozen core services and owns only
request shaping, pagination, idempotency and error-safe read models.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from contextvars import ContextVar
import base64
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable

import qrcode
from qrcode.constants import ERROR_CORRECT_L

from sqlalchemy import func, select, text

from src.api.errors import (
    ApiServiceError, conflict, contradiction, correction_target_conflict, idempotency_conflict,
    not_found, review_required, unsupported, validation,
)
from src.api.registry import load_capabilities
from src.api.serialization import canonical_request_hash, serialize
from src.application.services.application_services import WealthApplicationService
from src.db.database import Database
from src.models.entities import (
    Account, AuditLog, CanonicalTransaction, CorrectionEvent, CorrectionProposal,
    FundFlowRelation, JournalEntry, JournalLine, Payable, PayableSettlement, Person,
    Receivable, ReceivableSettlement, TransactionSource, TransactionGroup,
    ImportRecord, LiabilityAccount,
)
from src.services.corrections import CorrectionService, TargetStateConflict
from src.services.family_wealth_view_model import FamilyWealthViewModelBuilder
from src.services.financial_truth import FinancialTruthService
from src.services.fund_flow import UnifiedLedger
from src.services.obligation_reconciliation import (
    CURRENT_STATE_VALIDATION, HISTORICAL_RECONSTRUCTION,
)
from src.services.liabilities import LiabilityService


CANDIDATE = "PrivateWealthManager-1.0-RC25"
CORE_BASELINE = "PrivateWealthManager-1.0-RC7"
APPLICATION_VERSION = "1.0.0rc22"
API_VERSION = "v1"
SCHEMA_VERSION = 14
DEFAULT_HOST = "127.0.0.1"
MAX_INBOX_FILE_BYTES = 30 * 1024 * 1024
INBOX_ALLOWED_TYPES = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
    "application/pdf": ".pdf", "application/json": ".json", "text/csv": ".csv",
}
DEFAULT_RECEIVE_PORT = 8011
# Preview proposals are created inside a transaction that is always rolled
# back.  This explicit sentinel is never persisted as business history and is
# deliberately distinct from a caller-governed confirmation ``recorded_at``.
PREVIEW_ONLY_RECORDED_AT = "1970-01-01T00:00:00+00:00"
_AUTHORIZED_FINANCIAL_SCOPE: ContextVar[str | None] = ContextVar(
    "authorized_financial_scope", default=None)


def _aware(value: str | datetime, *, field: str = "timestamp") -> str:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise validation(f"{field} must be an ISO-8601 timestamp with timezone") from exc
    if parsed.tzinfo is None:
        raise validation(f"{field} must include an explicit timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _day_cutoff(value: str | datetime) -> str:
    text_value = str(value)
    if len(text_value) == 10:
        text_value += "T23:59:59.999999+00:00"
    return _aware(text_value, field="economic_as_of")


def _knowledge_cutoff(value: str | datetime) -> str:
    text_value = str(value)
    return _day_cutoff(text_value) if len(text_value) == 10 else _aware(
        value, field="knowledge_as_of")


def _scope(value: str | None) -> str:
    value = str(value or "personal").strip()
    if not value:
        raise validation("scope cannot be empty")
    authorized = _AUTHORIZED_FINANCIAL_SCOPE.get()
    if authorized is not None:
        # "personal" is the legacy/default request alias. It never grants the
        # caller access to that literal scope; the server-side household
        # binding decides the actual tenant scope.
        if value not in {"personal", authorized}:
            raise not_found("resource is unavailable")
        return authorized
    return value


class _PreviewRollback(Exception):
    def __init__(self, value):
        super().__init__("preview rollback")
        self.value = value


class S04ApplicationService:
    """Use-case façade consumed by routes; never a second accounting engine."""

    def __init__(self, db: Database):
        self.db = db
        self.wealth = WealthApplicationService(db)
        self.truth = FinancialTruthService(db)
        self.corrections = CorrectionService(db)
        self.ledger = UnifiedLedger(db)
        # S06 injects a transactional outbox here. S04/SQLite standalone keeps
        # this unset, preserving its frozen behavior and schema.
        self.outbox = None
        self._preview_artifacts: dict[int, dict[str, Any]] = {}
        # Receive sessions are intentionally process-local capability tokens.
        # Only a hash is retained; no token is persisted to the financial DB.
        self._receive_sessions: dict[str, dict[str, Any]] = {}
        # Preview tokens are scoped to one local service process.  A restart
        # invalidates unconfirmed previews fail-closed; confirmed operations
        # remain replayable through durable idempotency audit records.
        self._preview_signing_key = secrets.token_bytes(32)

    @staticmethod
    def bind_authorized_scope(financial_scope: str):
        return _AUTHORIZED_FINANCIAL_SCOPE.set(str(financial_scope))

    @staticmethod
    def reset_authorized_scope(token) -> None:
        _AUTHORIZED_FINANCIAL_SCOPE.reset(token)

    @staticmethod
    def _authorized_scope() -> str | None:
        return _AUTHORIZED_FINANCIAL_SCOPE.get()

    @staticmethod
    def _account_belongs_to_scope(session, account_id: int, scope: str) -> bool:
        return session.scalar(select(Account.id).join(
            Person, Person.id == Account.owner_id).where(
                Account.id == account_id, Person.scope == scope)) is not None

    @staticmethod
    def _obligation_belongs_to_scope(session, position_type: str,
                                     position_id: int, scope: str) -> bool:
        model = Receivable if position_type.upper() == "RECEIVABLE" else Payable
        return session.scalar(select(model.id).join(
            TransactionGroup, TransactionGroup.id == model.group_id).where(
                model.id == position_id, TransactionGroup.scope == scope)) is not None

    @staticmethod
    def _preview_semantics(proposal: dict[str, Any]) -> dict[str, Any]:
        return {
            key: proposal.get(key)
            for key in ("scope", "transaction_id", "proposal_type", "payload", "impact", "evidence", "model", "state")
        }

    @staticmethod
    def _proposal_lineage(session, transaction_id: int) -> list[dict[str, Any]]:
        proposals = session.scalars(select(CorrectionProposal).where(
            CorrectionProposal.transaction_id == transaction_id).order_by(
            CorrectionProposal.id)).all()
        lineage = []
        for proposal in proposals:
            event = session.scalar(select(CorrectionEvent).where(
                CorrectionEvent.proposal_id == proposal.id).order_by(
                CorrectionEvent.id.desc()).limit(1))
            lineage.append({
                "proposal_id": proposal.id,
                "proposal_type": proposal.proposal_type,
                "state": event.state if event else "IDLE",
                "payload_sha256": hashlib.sha256(
                    proposal.payload_json.encode("utf-8")).hexdigest(),
            })
        return lineage

    @staticmethod
    def _position_state(session, kind: str, position_id: int) -> dict[str, Any]:
        model = Receivable if kind == "RECEIVABLE" else Payable
        settlement_model = (ReceivableSettlement if kind == "RECEIVABLE"
                            else PayableSettlement)
        fk = (ReceivableSettlement.receivable_id if kind == "RECEIVABLE"
              else PayableSettlement.payable_id)
        position = session.get(model, position_id)
        if position is None:
            raise not_found(f"{kind} position not found", position_id=position_id)
        settlements = session.scalars(select(settlement_model).where(
            fk == position_id).order_by(settlement_model.id)).all()
        relation_field = (FundFlowRelation.receivable_id if kind == "RECEIVABLE"
                          else FundFlowRelation.payable_id)
        relations = session.scalars(select(FundFlowRelation).where(
            relation_field == position_id).order_by(FundFlowRelation.id)).all()
        return {
            "position_type": kind,
            "position_id": position.id,
            "group_id": position.group_id,
            "original_amount": str(position.original_amount),
            "remaining_amount": str(position.remaining_amount),
            "currency": position.currency,
            "status": position.status,
            "settlements": [{
                "id": row.id, "transaction_id": row.transaction_id,
                "amount": str(row.amount), "effective_at": row.effective_at,
                "recorded_at": row.recorded_at,
            } for row in settlements],
            "relations": [{
                "id": row.id, "transaction_id": row.transaction_id,
                "relation_type": row.relation_type, "amount": str(row.amount),
                "status": row.status,
            } for row in relations],
        }

    def _target_state(self, request: dict[str, Any]) -> dict[str, Any]:
        workflow = request.get("workflow")
        kind = request.get("kind", "RECLASSIFICATION")
        with self.db.session() as session:
            if workflow == "POSITION_REVERSAL":
                position_type = str(request["position_type"]).upper()
                return self._position_state(session, position_type, int(request["position_id"]))
            if workflow == "APPLIED_PROPOSAL_REVERSAL":
                proposal_id = int(request["applied_proposal_id"])
                proposal = session.get(CorrectionProposal, proposal_id)
                if proposal is None:
                    raise not_found("correction proposal not found", proposal_id=proposal_id)
                events = session.scalars(select(CorrectionEvent).where(
                    CorrectionEvent.proposal_id == proposal_id).order_by(
                    CorrectionEvent.id)).all()
                descendants = session.scalars(select(CorrectionProposal).where(
                    CorrectionProposal.proposal_type == "REVERSAL",
                    CorrectionProposal.payload_json.contains(
                        f'"target_proposal_id":{proposal_id}')).order_by(
                    CorrectionProposal.id)).all()
                return {
                    "target_type": "APPLIED_PROPOSAL",
                    "proposal_id": proposal.id,
                    "transaction_id": proposal.transaction_id,
                    "payload_sha256": hashlib.sha256(
                        proposal.payload_json.encode("utf-8")).hexdigest(),
                    "events": [{"id": row.id, "state": row.state,
                                "action": row.action, "recorded_at": row.recorded_at}
                               for row in events],
                    "reversal_proposal_ids": [row.id for row in descendants],
                }
            if kind == "SETTLEMENT":
                return self._position_state(session, "RECEIVABLE", int(request["receivable_id"]))
            transaction_id = int(request["transaction_id"])
            transaction = session.get(CanonicalTransaction, transaction_id)
            if transaction is None:
                raise not_found("correction target transaction not found",
                                transaction_id=transaction_id)
            return {
                "target_type": "CANONICAL_TRANSACTION",
                "transaction_id": transaction.id,
                "scope": transaction.scope,
                "identity": transaction.identity,
                "event_type": transaction.event_type,
                "amount": str(transaction.amount),
                "currency": transaction.currency,
                "effective_at": transaction.effective_at,
                "recorded_at": transaction.recorded_at,
                "status": transaction.status,
                "correction_lineage": self._proposal_lineage(session, transaction.id),
            }

    def _target_version(self, request: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        state = serialize(self._target_state(request))
        return canonical_request_hash(state), state

    def _assert_target_version(self, artifact: dict[str, Any]) -> None:
        current_version, current_state = self._target_version(artifact["request"])
        expected_version = artifact.get("target_version")
        if not expected_version or not hmac.compare_digest(current_version, expected_version):
            raise correction_target_conflict(
                "correction target changed after preview; request a new preview",
                expected_target_version=expected_version,
                current_target_version=current_version,
                target=artifact.get("target"),
            )

    def _encode_preview(self, request: dict[str, Any], proposal: dict[str, Any]) -> tuple[str, str, int, str]:
        financial_scope = _scope(request.get("scope"))
        fingerprint = canonical_request_hash({
            "request": request,
            "proposal": self._preview_semantics(proposal),
        })
        target_version, target_state = self._target_version(request)
        artifact = {
            "token_version": 1, "candidate": CANDIDATE,
            "request": request, "proposal_fingerprint": fingerprint,
            "financial_scope": financial_scope,
            "target_version": target_version,
            "target": {
                key: target_state[key] for key in (
                    "target_type", "transaction_id", "position_type", "position_id",
                    "proposal_id") if key in target_state
            },
        }
        raw = json.dumps(serialize(artifact), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
        signature = hmac.new(self._preview_signing_key, raw, hashlib.sha256).digest()
        token = (base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") + "." +
                 base64.urlsafe_b64encode(signature).decode("ascii").rstrip("="))
        handle = -int(fingerprint[:15], 16)
        self._preview_artifacts[handle] = {**artifact, "token": token}
        return token, fingerprint, handle, target_version

    def _decode_preview(self, token: str) -> dict[str, Any]:
        try:
            payload_part, signature_part = token.split(".", 1)
            raw = base64.urlsafe_b64decode(payload_part + "=" * (-len(payload_part) % 4))
            signature = base64.urlsafe_b64decode(
                signature_part + "=" * (-len(signature_part) % 4))
            canonical_payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
            canonical_signature = base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")
            if payload_part != canonical_payload or signature_part != canonical_signature:
                raise ValueError("non-canonical token encoding")
            expected = hmac.new(self._preview_signing_key, raw, hashlib.sha256).digest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError("signature mismatch")
            artifact = json.loads(raw.decode("utf-8"))
        except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise validation("preview token is invalid or has been tampered with") from exc
        if artifact.get("token_version") != 1 or artifact.get("candidate") != CANDIDATE:
            raise conflict("preview token candidate or version mismatch")
        return artifact

    def _materialize_preview(self, artifact: dict[str, Any], *, recorded_at: str) -> dict[str, Any]:
        payload = dict(artifact["request"])
        kind = payload.get("kind", "RECLASSIFICATION")
        if kind == "RECLASSIFICATION":
            proposal = self.corrections.propose_reclassification(
                payload["transaction_id"], payload["allocations"],
                scope=_scope(payload.get("scope")),
                payer_account_id=payload.get("payer_account_id"),
                model_name=payload.get("model_name", "S04_API"),
                recorded_at=recorded_at)
        elif kind == "SETTLEMENT":
            proposal = self.corrections.propose_settlement(
                payload["receivable_id"], payload["receiving_account_id"],
                Decimal(str(payload["amount"])),
                _aware(payload["occurred_at"], field="occurred_at"),
                scope=_scope(payload.get("scope")),
                model_name=payload.get("model_name", "S04_API"),
                recorded_at=recorded_at)
        else:
            raise unsupported(f"unsupported correction preview kind: {kind}")
        actual = canonical_request_hash({
            "request": payload, "proposal": self._preview_semantics(proposal),
        })
        if actual != artifact.get("proposal_fingerprint"):
            raise conflict("preview no longer matches current deterministic validation")
        return proposal

    def _materialize_reversal_preview(self, artifact: dict[str, Any], *, recorded_at: str) -> dict[str, Any]:
        payload = dict(artifact["request"])
        workflow = payload.pop("workflow", None)
        if workflow == "POSITION_REVERSAL":
            proposal = self.corrections.propose_position_reversal(
                payload["position_type"], payload["position_id"],
                actor=payload["actor"], reason=payload["reason"],
                recorded_at=recorded_at)
        elif workflow == "APPLIED_PROPOSAL_REVERSAL":
            proposal = self.corrections.propose_reversal(
                payload["applied_proposal_id"], actor=payload["actor"],
                reason=payload["reason"], recorded_at=recorded_at)
        else:
            raise validation("preview token has an unsupported reversal workflow")
        actual = canonical_request_hash({
            "request": artifact["request"],
            "proposal": self._preview_semantics(proposal),
        })
        if actual != artifact.get("proposal_fingerprint"):
            raise conflict("reversal preview no longer matches deterministic validation")
        return proposal

    @staticmethod
    def version() -> dict[str, Any]:
        return {
            "application_version": APPLICATION_VERSION,
            "candidate": CANDIDATE,
            "core_baseline": CORE_BASELINE,
            "schema": SCHEMA_VERSION,
            "schema_version": SCHEMA_VERSION,
            "api_version": API_VERSION,
        }

    def health(self) -> dict[str, Any]:
        try:
            with self.db.session() as session:
                session.execute(text("SELECT 1")).scalar()
                schema = session.execute(
                    text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")
                ).scalar()
            return {
                "status": "ok",
                "version": APPLICATION_VERSION,
                "candidate": CANDIDATE,
                "schema_version": int(schema or 0),
                "database_connectivity": "ok",
                "core_available": int(schema or 0) == SCHEMA_VERSION,
            }
        except Exception as exc:  # operational health must not leak internals
            return {
                "status": "degraded",
                "version": APPLICATION_VERSION,
                "candidate": CANDIDATE,
                "schema_version": SCHEMA_VERSION,
                "database_connectivity": "unavailable",
                "core_available": False,
                "reason": type(exc).__name__,
            }

    def capabilities(self) -> dict[str, Any]:
        return {
            "candidate": CANDIDATE,
            "core_baseline": CORE_BASELINE,
            "schema": SCHEMA_VERSION,
            "api_version": API_VERSION,
            "capabilities": load_capabilities(),
            "future_stage_capabilities": {
                "react": False, "nas": False, "postgresql": False,
                "iphone": False, "market_data": False, "ai_gateway": False,
            },
        }

    def accounts(self, *, scope: str = "personal", as_of: str | None = None) -> dict[str, Any]:
        scope = _scope(scope)
        with self.db.session() as session:
            rows = session.scalars(select(Account).order_by(Account.id)).all()
            owners = {
                row.id: row
                for row in session.scalars(select(Person)).all()
            }
        items = []
        for row in rows:
            owner = owners.get(row.owner_id)
            if self._authorized_scope() is not None and owner is None:
                continue
            if owner is not None and owner.scope != scope:
                continue
            items.append({
                "id": row.id, "name": row.name, "platform": row.platform,
                "alias": row.alias, "type": row.account_type,
                "institution_type": row.institution_type,
                "ownership": owner.display_name if owner is not None else "UNKNOWN",
                "scope": scope, "status": "ACTIVE" if row.active else "INACTIVE",
                "currency": row.currency, "as_of": as_of,
                "quality": "UNKNOWN",
                "provenance": {"source": "account_master", "source_ids": [row.id]},
            })
        return {"items": items, "count": len(items), "scope": scope, "as_of": as_of}

    def liabilities(self, *, economic_as_of: str, scope: str = "personal",
                    currency: str = "CNY") -> dict[str, Any]:
        """Project the deterministic liability service without writing or inferring."""
        scope = _scope(scope)
        cutoff = _day_cutoff(economic_as_of)
        day = cutoff[:10]
        overview = LiabilityService(self.db).overview(day, currency, scope=scope)
        with self.db.session() as session:
            rows = session.scalars(select(LiabilityAccount).order_by(LiabilityAccount.id)).all()
            owners = {row.id: row for row in session.scalars(select(Person)).all()}
        by_id = {row.id: row for row in rows}

        def status(value, *, stale=False):
            if value is None:
                return "UNKNOWN"
            return "STALE" if stale else "VERIFIED"

        items = []
        for row in overview.get("rows", []):
            account = by_id.get(row["id"])
            owner = owners.get(account.owner_id) if account else None
            stale = bool(row.get("stale"))
            items.append({
                "liability_id": row["id"], "display_name": row["name"],
                "liability_type": row["type"], "institution": row["platform"],
                "account_id": None, "currency": row["currency"],
                "balance": row.get("balance"),
                "balance_status": status(row.get("balance"), stale=stale),
                "quality": "STALE" if stale else ("VERIFIED" if row.get("balance") is not None else "UNKNOWN"),
                "apr": row.get("rate"), "apr_status": status(row.get("rate")),
                "due_date": row.get("due_date"), "due_date_status": status(row.get("due_date")),
                "minimum_payment": row.get("minimum"),
                "minimum_payment_status": status(row.get("minimum")),
                "owner": owner.display_name if owner else "UNKNOWN",
                "scope": scope, "as_of": row.get("date") or day,
                "last_updated": row.get("date"),
                "reconciliation_status": "REVIEW_REQUIRED" if stale or row.get("balance") is None else "VERIFIED",
                "source_summary": "liability_snapshots" if row.get("date") else "NO_BALANCE_EVIDENCE",
            })
        quality = "REVIEW_REQUIRED" if any(i["quality"] in {"UNKNOWN", "STALE"} for i in items) else "VERIFIED"
        return {"items": items, "count": len(items), "total": overview.get("total"),
                "currency": currency, "scope": scope, "as_of": cutoff,
                "quality": quality, "source": "LiabilityService.overview"}

    def liability_detail(self, liability_id: int, *, economic_as_of: str,
                         scope: str = "personal", currency: str = "CNY") -> dict[str, Any]:
        result = self.liabilities(economic_as_of=economic_as_of, scope=scope, currency=currency)
        item = next((row for row in result["items"] if row["liability_id"] == liability_id), None)
        if item is None:
            raise not_found("liability not found", liability_id=liability_id)
        with self.db.session() as session:
            payments = session.execute(select(
                # Keep this projection intentionally small and read-only.
                # Decimal values are serialized by the API boundary.
                LiabilityAccount.id
            ).where(LiabilityAccount.id == liability_id)).first()
            history_rows = []
            if payments:
                from src.models.entities import LiabilityPayment
                history_rows = session.scalars(select(LiabilityPayment).where(
                    LiabilityPayment.liability_id == liability_id
                ).order_by(LiabilityPayment.occurred_at, LiabilityPayment.id)).all()
        item = dict(item)
        item["repayment_history"] = [{"id": row.id, "amount": row.amount,
                                      "as_of": row.occurred_at, "status": "RECORDED",
                                      "source": row.source} for row in history_rows]
        item["linked_account"] = item.get("institution")
        item["evidence"] = [{"kind": "liability_snapshot", "source": item["source_summary"],
                              "as_of": item["as_of"], "status": item["quality"]}]
        return item

    @staticmethod
    def _safe_filename(filename: str, mime_type: str) -> tuple[str, str]:
        name = Path(str(filename)).name
        if not name or name in {".", ".."} or name != str(filename) or ".." in Path(str(filename)).parts:
            raise validation("filename must be a safe basename")
        suffix = Path(name).suffix.lower()
        expected = INBOX_ALLOWED_TYPES.get(str(mime_type).split(";", 1)[0].lower())
        if expected is None or suffix != expected:
            raise validation("unsupported file type")
        return name, expected

    @staticmethod
    def _receive_public_endpoint() -> tuple[str | None, int, bool, str]:
        """Resolve the advertised upload-only endpoint without guessing a LAN IP."""
        host = os.getenv("PWOS_RECEIVE_HOST", "").strip()
        raw_port = os.getenv("PWOS_RECEIVE_PORT", str(DEFAULT_RECEIVE_PORT)).strip()
        try:
            port = int(raw_port)
        except ValueError as exc:
            raise validation("PWOS_RECEIVE_PORT must be an integer") from exc
        if port < 1 or port > 65535:
            raise validation("PWOS_RECEIVE_PORT must be between 1 and 65535")
        if not host:
            return None, port, False, "PWOS_RECEIVE_HOST_REQUIRED"
        if any(part in host for part in ("://", "/", "?", "#", "@")) or any(ch.isspace() for ch in host):
            raise validation("PWOS_RECEIVE_HOST must be a host name or LAN IP only")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", host):
                raise validation("PWOS_RECEIVE_HOST is invalid")
        else:
            if address.is_loopback or address.is_unspecified or not address.is_private:
                return host, port, False, "PHONE_REACHABLE_LAN_HOST_REQUIRED"
        return host, port, True, "READY"

    @staticmethod
    def _qr_png_data_uri(value: str) -> str:
        # A low-density, generous-border QR is more reliable for ordinary
        # phone cameras and deterministic decoder acceptance than the generic
        # convenience defaults for this moderately long capability URL.
        encoder = qrcode.QRCode(
            version=None, error_correction=ERROR_CORRECT_L,
            box_size=12, border=6,
        )
        encoder.add_data(value)
        encoder.make(fit=True)
        image = encoder.make_image(fill_color="black", back_color="white")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")

    def create_receive_session(self, *, account_id: int | None = None,
                               ttl_seconds: int = 600, connection: str = 'home_wifi') -> dict[str, Any]:
        if connection not in ('home_wifi', 'tailscale'):
            raise validation('unknown phone connection')
        scope = _scope(None)
        ttl_seconds = int(ttl_seconds)
        if ttl_seconds < 1 or ttl_seconds > 1800:
            raise validation("ttl_seconds must be between 1 and 1800")
        with self.db.session() as session:
            if account_id is not None and not self._account_belongs_to_scope(
                    session, account_id, scope):
                raise not_found("account not found", account_id=account_id)
            if account_id is None:
                fallback = session.scalar(select(Account).join(
                    Person, Person.id == Account.owner_id).where(
                        Person.scope == scope).order_by(Account.id))
                account_id = fallback.id if fallback else None
        session_id = secrets.token_urlsafe(12)
        token = secrets.token_urlsafe(24)
        now = datetime.now(timezone.utc)
        expires = now.timestamp() + ttl_seconds
        host, port, phone_reachable, configuration_status = self._receive_public_endpoint()
        public_base = getattr(self, 'receive_public_base_url', None)
        bases = getattr(self, 'receive_public_bases', None)
        if bases is not None:
            public_base = bases[connection]
        if public_base:
            host, phone_reachable, configuration_status = public_base.split('/')[2], True, 'READY'
        receive_url = None
        qr_image_data_url = None
        if phone_reachable and host:
            # The fragment never reaches access logs. The phone page moves the
            # token into JS memory and removes the fragment immediately.
            receive_url = f"{public_base}/receive/{session_id}#token={token}" if public_base else f"http://{host}:{port}/receive/{session_id}#token={token}"
            qr_image_data_url = self._qr_png_data_uri(receive_url)
        self._receive_sessions[session_id] = {
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "financial_scope": scope,
            "account_id": account_id, "created_at": now.isoformat(),
            "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat(),
            "expires_monotonic": time.monotonic() + ttl_seconds,
            "status": "ACTIVE", "received_count": 0,
            "phone_reachable": phone_reachable,
            "host_summary": host if public_base else (f"{host}:{port}" if host else None),
            "configuration_status": configuration_status,
        }
        return {"session_id": session_id, "token": token, "created_at": now.isoformat(),
                "expires_at": self._receive_sessions[session_id]["expires_at"],
                "status": "ACTIVE", "received_count": 0,
                "receive_url": receive_url, "qr_image_data_url": qr_image_data_url,
                "phone_reachable": phone_reachable,
                "host_summary": self._receive_sessions[session_id]["host_summary"],
                "configuration_status": configuration_status}

    def _receive_session(self, session_id: str, token: str | None = None) -> dict[str, Any]:
        row = self._receive_sessions.get(session_id)
        if row is None:
            raise not_found("receive session not found")
        authorized = self._authorized_scope()
        if authorized is not None and row.get("financial_scope") != authorized:
            raise not_found("receive session not found")
        if row["status"] == "ACTIVE" and time.monotonic() >= row["expires_monotonic"]:
            row["status"] = "EXPIRED"
        if token is not None and not hmac.compare_digest(
                hashlib.sha256(str(token).encode()).hexdigest(), row["token_hash"]):
            raise validation("invalid receive session token")
        if row["status"] != "ACTIVE":
            raise conflict("receive session is not active", status=row["status"])
        return row

    def receive_inbox_file(self, session_id: str, token: str, *, filename: str,
                           mime_type: str, content_base64: str,
                           account_id: int | None = None) -> dict[str, Any]:
        session_row = self._receive_session(session_id, token)
        safe_name, suffix = self._safe_filename(filename, mime_type)
        try:
            content = base64.b64decode(content_base64, validate=True)
        except Exception as exc:
            raise validation("content_base64 is invalid") from exc
        if not content or len(content) > MAX_INBOX_FILE_BYTES:
            raise validation("file exceeds the 30 MB receive limit")
        digest = hashlib.sha256(content).hexdigest()
        target_account = account_id if account_id is not None else session_row.get("account_id")
        with self.db.atomic():
            with self.db.session() as db_session:
                if target_account is None:
                    raise review_required("no account binding; item requires review")
                if not self._account_belongs_to_scope(
                        db_session, target_account, session_row["financial_scope"]):
                    raise not_found("account not found", account_id=target_account)
                existing = db_session.scalar(select(ImportRecord).where(
                    ImportRecord.account_id == target_account,
                    ImportRecord.source_path_or_hash == digest))
                if existing is not None:
                    session_row["received_count"] += 1
                    return self._inbox_item_from_record(existing)
                root = self.db.storage_root if hasattr(self.db, "storage_root") else self.db.path.parent
                folder = root / "imports"
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / f"{digest}{suffix}"
                if not target.exists():
                    with target.open("xb") as stream:
                        stream.write(content)
                review_state = "REVIEW_REQUIRED" if account_id is None else "RECEIVED"
                payload = {"channel": "s05_inbox", "session_id": session_id,
                           "filename": safe_name, "mime_type": mime_type,
                           "size": len(content), "content_hash": digest,
                           "review_state": review_state, "source_path": str(target.resolve())}
                record = ImportRecord(account_id=target_account, source_type="s05_inbox",
                    source_path_or_hash=digest,
                    status="REVIEW_REQUIRED" if review_state == "REVIEW_REQUIRED" else "RECEIVED",
                    raw_json=json.dumps(payload, ensure_ascii=False, sort_keys=True))
                db_session.add(record)
                db_session.flush()
                result = self._inbox_item_from_record(record)
        session_row["received_count"] += 1
        return result

    @staticmethod
    def _inbox_item_from_record(record: ImportRecord) -> dict[str, Any]:
        try:
            payload = json.loads(record.raw_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        return {"item_id": record.id, "received_at": record.parsed_at,
                "source_kind": record.source_type,
                "filename_safe": payload.get("filename", "unknown"),
                "content_hash": payload.get("content_hash", record.source_path_or_hash),
                "mime_type": payload.get("mime_type", "application/octet-stream"),
                "size": int(payload.get("size", 0) or 0),
                "status": record.status if record.status in {"RECEIVED", "REVIEW_REQUIRED", "UNSUPPORTED", "FAILED"} else "REVIEW_REQUIRED",
                "review_state": payload.get("review_state", "REVIEW_REQUIRED"),
                "account_id": record.account_id, "source_reference": record.source_path_or_hash}

    def inbox_items(self) -> dict[str, Any]:
        scope = _scope(None)
        with self.db.session() as session:
            records = session.scalars(select(ImportRecord).join(
                Account, Account.id == ImportRecord.account_id).join(
                Person, Person.id == Account.owner_id).where(
                ImportRecord.source_type == "s05_inbox",
                Person.scope == scope).order_by(ImportRecord.id.desc())).all()
            items = [self._inbox_item_from_record(record) for record in records]
        return {"items": items, "count": len(items)}

    def inbox_item(self, item_id: int) -> dict[str, Any]:
        scope = _scope(None)
        with self.db.session() as session:
            record = session.scalar(select(ImportRecord).join(
                Account, Account.id == ImportRecord.account_id).join(
                Person, Person.id == Account.owner_id).where(
                ImportRecord.id == item_id,
                ImportRecord.source_type == "s05_inbox",
                Person.scope == scope))
            if record is None:
                raise not_found("inbox item not found", item_id=item_id)
            return {"item": self._inbox_item_from_record(record)}

    def receive_session_status(self, session_id: str, token: str | None = None) -> dict[str, Any]:
        row = self._receive_sessions.get(session_id)
        if row is None:
            raise not_found("receive session not found")
        authorized = self._authorized_scope()
        if authorized is not None and row.get('financial_scope') != authorized:
            raise not_found('receive session not found')
        if token is not None:
            self._receive_session(session_id, token)
        elif row["status"] == "ACTIVE" and time.monotonic() >= row["expires_monotonic"]:
            row["status"] = "EXPIRED"
        return {"session_id": session_id, "token": None, "created_at": row["created_at"],
                "expires_at": row["expires_at"], "status": row["status"],
                "received_count": row["received_count"], "receive_url": None,
                "qr_image_data_url": None,
                "phone_reachable": bool(row.get("phone_reachable")),
                "host_summary": row.get("host_summary"),
                "configuration_status": row.get("configuration_status", "UNKNOWN")}

    def revoke_receive_session(self, session_id: str, token: str) -> dict[str, Any]:
        row = self._receive_session(session_id, token)
        row["status"] = "REVOKED"
        return self.receive_session_status(session_id)

    def ledger_view(self, *, economic_as_of: str, knowledge_as_of: str | None = None,
                    scope: str = "personal", currency: str = "CNY",
                    account: str | None = None, entity_group_id: int | None = None,
                    page: int = 1, page_size: int = 100) -> dict[str, Any]:
        scope = _scope(scope)
        cutoff = _day_cutoff(economic_as_of)
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        if page < 1 or page_size < 1 or page_size > 1000:
            raise validation("page must be >= 1 and page_size must be between 1 and 1000")
        with self.db.session() as session:
            query = (select(JournalEntry, JournalLine, CanonicalTransaction)
                     .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
                     .join(CanonicalTransaction,
                           CanonicalTransaction.id == JournalEntry.transaction_id)
                     .where(CanonicalTransaction.scope == scope,
                            JournalEntry.currency == currency,
                            JournalEntry.effective_at <= cutoff))
            if known:
                query = query.where(JournalEntry.posted_at <= known)
            if account:
                query = query.where(JournalLine.account_code == account)
            if entity_group_id is not None:
                query = query.join(
                    FundFlowRelation,
                    FundFlowRelation.transaction_id == CanonicalTransaction.id,
                ).where(FundFlowRelation.group_id == entity_group_id)
            query = query.order_by(JournalEntry.effective_at, JournalLine.id)
            rows = session.execute(query).all()
            total = len(rows)
            start = (page - 1) * page_size
            page_rows = rows[start:start + page_size]
            items = []
            for entry, line, transaction in page_rows:
                sources = session.scalars(select(TransactionSource.provider).where(
                    TransactionSource.transaction_id == transaction.id)).all()
                items.append({
                    "entry_id": entry.id, "transaction_id": transaction.id,
                    "effective_at": entry.effective_at,
                    "recorded_at": transaction.recorded_at,
                    "posted_at": entry.posted_at,
                    "event_type": transaction.event_type,
                    "account_code": line.account_code,
                    "debit": line.debit, "credit": line.credit,
                    "amount": line.debit - line.credit,
                    "currency": entry.currency,
                    "status": transaction.status,
                    "quality": transaction.temporal_quality,
                    "provenance": {"transaction_id": transaction.id,
                                   "providers": sorted(set(sources))},
                })
        return {
            "items": items, "total": total, "page": page,
            "page_size": page_size, "economic_as_of": cutoff,
            "knowledge_as_of": known,
            "truth_mode": "HISTORICAL_KNOWLEDGE_TRUTH" if known
            else "RESTATED_ECONOMIC_TRUTH",
        }

    def financial_truth(self, *, economic_as_of: str, knowledge_as_of: str | None = None,
                        scope: str = "personal", currency: str = "CNY") -> dict[str, Any]:
        cutoff = _day_cutoff(economic_as_of)
        known = _knowledge_cutoff(knowledge_as_of) if knowledge_as_of else None
        try:
            result = self.truth.view(_scope(scope), cutoff, currency, knowledge_as_of=known)
        except ValueError as exc:
            raise validation(str(exc)) from exc
        return {
            "value": result.get("net_worth"),
            "quality": result.get("status"),
            "components": {
                "assets": result.get("assets"),
                "financial_assets": result.get("financial_assets"),
                "non_financial_assets": result.get("non_financial_assets"),
                "cash": result.get("cash"),
                "investment_assets": result.get("investment_assets"),
                "receivables": result.get("receivables"),
                "liabilities": result.get("liabilities"),
                "payables": result.get("payables"),
            },
            **result,
            "economic_as_of": cutoff,
            "knowledge_as_of": known,
            "truth_mode": result.get("truth_mode"),
            "contradictions": result.get("reconciliation_contradictions", []),
            "reconciliation_state": (
                "RECONCILIATION_CONTRADICTION"
                if result.get("reconciliation_contradictions")
                else "VERIFIED"
            ),
            "provenance": {
                "source": "FinancialTruthService",
                "core_baseline": CORE_BASELINE,
                "quality": result.get("status"),
            },
        }

    def reconciliation(self, *, position_type: str | None = None,
                       position_id: int | None = None,
                       economic_as_of: str | None = None,
                       knowledge_as_of: str | None = None,
                       mode: str = CURRENT_STATE_VALIDATION,
                       scope: str = "personal", currency: str = "CNY") -> dict[str, Any]:
        if (position_type is None) != (position_id is None):
            raise validation("position_type and position_id must be supplied together")
        if mode not in {CURRENT_STATE_VALIDATION, HISTORICAL_RECONSTRUCTION}:
            raise validation("unsupported reconciliation mode", supported_modes=[
                CURRENT_STATE_VALIDATION, HISTORICAL_RECONSTRUCTION])
        if position_type:
            scope = _scope(scope)
            with self.db.session() as session:
                if not self._obligation_belongs_to_scope(
                        session, position_type, int(position_id), scope):
                    raise not_found("position not found")
            if mode == HISTORICAL_RECONSTRUCTION and not economic_as_of:
                raise validation("economic_as_of is required for historical reconstruction")
            try:
                result = self.ledger.obligation_reconciliation(
                    position_type, position_id, mode=mode,
                    economic_as_of=_day_cutoff(economic_as_of) if economic_as_of else None,
                    knowledge_as_of=_knowledge_cutoff(knowledge_as_of)
                    if knowledge_as_of else None)
            except ValueError as exc:
                if "not found" in str(exc).lower():
                    raise not_found(str(exc)) from exc
                raise validation(str(exc)) from exc
            return {
                **result,
                "status": result.get("status"),
                "reconciliation_state": result.get("status"),
                "obligation_reconciliation_holds": result.get("status") !=
                "RECONCILIATION_CONTRADICTION",
                "provenance": {"source": "obligation_reconciliation",
                               "mode": mode, "position_type": position_type,
                               "position_id": position_id},
            }
        if not economic_as_of:
            raise validation("economic_as_of is required when no position is selected")
        result = self.financial_truth(economic_as_of=economic_as_of,
                                      knowledge_as_of=knowledge_as_of,
                                      scope=scope, currency=currency)
        return {
            "status": result["status"],
            "reconciliation_state": "RECONCILIATION_CONTRADICTION"
            if result.get("reconciliation_contradictions") else "VERIFIED",
            "obligation_reconciliation_holds": result.get("obligation_reconciliation_holds"),
            "value": result.get("value"),
            "contradictions": result.get("reconciliation_contradictions", []),
            "economic_as_of": result.get("economic_as_of"),
            "knowledge_as_of": result.get("knowledge_as_of"),
            "provenance": result.get("provenance"),
        }

    def attention_required(self, *, economic_as_of: str, knowledge_as_of: str | None = None,
                           scope: str = "personal", currency: str = "CNY") -> dict[str, Any]:
        truth = self.financial_truth(economic_as_of=economic_as_of,
                                     knowledge_as_of=knowledge_as_of,
                                     scope=scope, currency=currency)
        items: list[dict[str, Any]] = []
        for field, status in (("missing", "INSUFFICIENT_EVIDENCE"),
                              ("estimates", "ESTIMATED"), ("stale", "STALE"),
                              ("suspense", "REVIEW_REQUIRED"),
                              ("reconciliation_contradictions", "RECONCILIATION_CONTRADICTION")):
            for item in truth.get(field, []) or []:
                items.append({"kind": field, "status": status, "details": item})
        return {
            "status": "REVIEW_REQUIRED" if items else truth.get("status"),
            "items": items, "count": len(items),
            "economic_as_of": truth.get("economic_as_of"),
            "knowledge_as_of": truth.get("knowledge_as_of"),
            "provenance": truth.get("provenance"),
        }

    def family_wealth_view(self, *, economic_as_of: str,
                           knowledge_as_of: str | None = None,
                           scope: str = "personal", currency: str = "CNY") -> dict[str, Any]:
        requested = str(economic_as_of)
        cutoff = _day_cutoff(requested)
        knowledge_cutoff = (_knowledge_cutoff(knowledge_as_of)
                            if knowledge_as_of else None)
        day = cutoff[:10]
        try:
            model = FamilyWealthViewModelBuilder(self.db).build(
                cutoff, _scope(scope), currency, knowledge_as_of=knowledge_cutoff)
        except ValueError as exc:
            raise validation(str(exc)) from exc
        truth = model.get("truth", {})
        by_module = {node.get("module_id"): node for node in model.get("nodes", [])}

        def component(module: str, *, unavailable: bool = False):
            node = by_module.get(module) or {}
            value = node.get("amount")
            if unavailable or value is None:
                return {"value": None, "status": "UNAVAILABLE",
                        "quality": "REVIEW_REQUIRED", "provenance": []}
            return {"value": value, "status": node.get("amount_status", "UNKNOWN"),
                    "quality": node.get("data_quality", "UNKNOWN"),
                    "provenance": [{"module_id": module,
                                    "updated_at": node.get("updated_at")}]} 

        alerts = list(model.get("alerts", []))
        if truth.get("reconciliation_contradictions"):
            alerts.append("存在未解决的应收/应付对账矛盾")
        return {
            "net_worth": model.get("net_worth"),
            "investable_assets": model.get("investable_assets"),
            "cash": component("cash_management"),
            "equities": component("equity_portfolio"),
            "bonds": component("bond_portfolio"),
            "gold": component("gold"),
            "real_estate": component("real_estate"),
            "retirement": component("goal_retirement", unavailable=True),
            "provident_fund": {"value": None, "status": "UNAVAILABLE",
                               "quality": "REVIEW_REQUIRED", "provenance": []},
            "liabilities": model.get("liabilities"),
            "data_quality": model.get("data_quality"),
            "alerts": alerts,
            "attention_required": bool(alerts),
            "as_of": day if len(requested) == 10 else cutoff,
            "knowledge_as_of": knowledge_cutoff,
            "provenance": {
                "source": "FamilyWealthViewModelBuilder",
                "truth_mode": truth.get("truth_mode"),
                "source_quality": model.get("data_quality"),
            },
        }

    def _run_preview(self, fn: Callable[[], Any]) -> Any:
        try:
            with self.db.atomic():
                result = fn()
                raise _PreviewRollback(result)
        except _PreviewRollback as rollback:
            return rollback.value

    def correction_preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        kind = payload.get("kind", "RECLASSIFICATION")
        try:
            scope = _scope(payload.get("scope"))
            if kind == "RECLASSIFICATION":
                if payload.get("transaction_id") is None or not payload.get("allocations"):
                    raise validation("transaction_id and allocations are required")
                with self.db.session() as session:
                    transaction = session.get(CanonicalTransaction, payload["transaction_id"])
                    if transaction is None or transaction.scope != scope:
                        raise not_found("transaction not found")
                    if payload.get("payer_account_id") is not None and not \
                            self._account_belongs_to_scope(
                                session, payload["payer_account_id"], scope):
                        raise not_found("account not found")
                result = self._run_preview(lambda: self.corrections.propose_reclassification(
                    payload["transaction_id"], payload["allocations"],
                    scope=scope,
                    payer_account_id=payload.get("payer_account_id"),
                    model_name=payload.get("model_name", "S04_API"),
                    recorded_at=PREVIEW_ONLY_RECORDED_AT))
            elif kind == "SETTLEMENT":
                required = ("receivable_id", "receiving_account_id", "amount", "occurred_at")
                if any(payload.get(name) is None for name in required):
                    raise validation("settlement preview requires receivable_id, receiving_account_id, amount and occurred_at")
                with self.db.session() as session:
                    if not self._obligation_belongs_to_scope(
                            session, "RECEIVABLE", payload["receivable_id"], scope):
                        raise not_found("receivable not found")
                    if not self._account_belongs_to_scope(
                            session, payload["receiving_account_id"], scope):
                        raise not_found("account not found")
                result = self._run_preview(lambda: self.corrections.propose_settlement(
                    payload["receivable_id"], payload["receiving_account_id"],
                    Decimal(str(payload["amount"])), _aware(payload["occurred_at"], field="occurred_at"),
                    scope=scope, model_name=payload.get("model_name", "S04_API"),
                    recorded_at=PREVIEW_ONLY_RECORDED_AT))
            else:
                raise unsupported(f"unsupported correction preview kind: {kind}")
        except ApiServiceError:
            raise
        except TargetStateConflict as exc:
            raise correction_target_conflict(
                str(exc), expected_target_version=exc.expected,
                current_target_version=exc.current) from exc
        except ValueError as exc:
            raise validation(str(exc)) from exc
        normalized = serialize(payload)
        token, fingerprint, handle, target_version = self._encode_preview(normalized, result)
        public_proposal = dict(result)
        public_proposal["id"] = handle
        public_proposal["ephemeral"] = True
        return {
            "writes_database": False, "status": result.get("state"),
            "proposal": public_proposal, "preview_token": token,
            "preview_fingerprint": fingerprint, "candidate": CANDIDATE,
            "target_version": target_version, "token_version": 1,
        }

    def reversal_preview(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            scope = _scope(payload.get("scope"))
            if payload.get("position_type") is not None:
                with self.db.session() as session:
                    if not self._obligation_belongs_to_scope(
                            session, payload["position_type"],
                            int(payload["position_id"]), scope):
                        raise not_found("position not found")
                request = {**serialize(payload), "workflow": "POSITION_REVERSAL"}
                result = self._run_preview(lambda: self.corrections.propose_position_reversal(
                    payload["position_type"], payload["position_id"],
                    actor=payload["actor"], reason=payload["reason"],
                    recorded_at=PREVIEW_ONLY_RECORDED_AT))
            elif payload.get("applied_proposal_id") is not None:
                proposal = self.corrections.get(payload["applied_proposal_id"])
                if proposal.get("scope") != scope:
                    raise not_found("correction proposal not found")
                request = {**serialize(payload), "workflow": "APPLIED_PROPOSAL_REVERSAL"}
                result = self._run_preview(lambda: self.corrections.propose_reversal(
                    payload["applied_proposal_id"], actor=payload["actor"],
                    reason=payload["reason"], recorded_at=PREVIEW_ONLY_RECORDED_AT))
            else:
                raise validation("a reversal target is required")
        except ValueError as exc:
            raise validation(str(exc)) from exc
        token, fingerprint, handle, target_version = self._encode_preview(request, result)
        public_proposal = dict(result)
        public_proposal["id"] = handle
        public_proposal["ephemeral"] = True
        return {
            "writes_database": False, "status": result.get("state"),
            "proposal": public_proposal, "preview_token": token,
            "preview_fingerprint": fingerprint, "candidate": CANDIDATE,
            "target_version": target_version, "token_version": 1,
        }

    def _stored_idempotency(self, key: str, operation: str, request_hash: str):
        with self.db.session() as session:
            rows = session.scalars(select(AuditLog).where(
                AuditLog.action == "S04_IDEMPOTENCY").order_by(AuditLog.id.desc())).all()
            for row in rows:
                try:
                    payload = json.loads(row.payload)
                except (TypeError, ValueError):
                    continue
                if payload.get("key") != key or payload.get("operation") != operation:
                    continue
                if payload.get("request_hash") != request_hash:
                    raise idempotency_conflict(
                        "the idempotency key was already used with a different payload",
                        key=key, operation=operation)
                response = payload.get("response") or {}
                response["idempotent_replay"] = True
                return response
        return None

    def _preview_was_confirmed(self, fingerprint: str, operation: str) -> bool:
        with self.db.session() as session:
            rows = session.scalars(select(AuditLog).where(
                AuditLog.action == "S04_IDEMPOTENCY").order_by(AuditLog.id.desc())).all()
            for row in rows:
                try:
                    audit = json.loads(row.payload)
                except (TypeError, ValueError):
                    continue
                response = audit.get("response") or {}
                if (audit.get("operation") == operation and
                        response.get("preview_fingerprint") == fingerprint):
                    return True
        return False

    def _confirm_with_idempotency(self, *, operation: str, key: str | None,
                                  payload: dict[str, Any], fn: Callable[[], dict[str, Any]]):
        key = str(key or "").strip()
        if not key:
            raise validation("Idempotency-Key is required for confirmation")
        request_hash = canonical_request_hash(payload)
        replay = self._stored_idempotency(key, operation, request_hash)
        if replay is not None:
            return replay
        with self.db.atomic():
            replay = self._stored_idempotency(key, operation, request_hash)
            if replay is not None:
                return replay
            result = fn()
            response = {
                "status": result.get("state", result.get("status", "APPLIED")),
                "proposal": result,
                "idempotency_key": key,
                "confirmation_id": f"{operation.lower()}-{request_hash[:20]}",
                "idempotent_replay": False,
            }
            if payload.get("preview_fingerprint"):
                response["preview_fingerprint"] = payload["preview_fingerprint"]
            with self.db.session() as session:
                session.add(AuditLog(action="S04_IDEMPOTENCY", payload=json.dumps({
                    "key": key, "operation": operation,
                    "request_hash": request_hash, "response": serialize(response),
                }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))))
                if self.outbox is not None:
                    self.outbox.enqueue(session, "FINANCIAL_MUTATION_COMMITTED", {
                        "operation": operation,
                        "confirmation_id": response["confirmation_id"],
                        "idempotency_key_hash": hashlib.sha256(key.encode("utf-8")).hexdigest(),
                    }, event_id=response["confirmation_id"])
            return response

    def correction_confirm(self, payload: dict[str, Any], *, idempotency_key: str | None) -> dict[str, Any]:
        if not payload.get("confirmed"):
            raise validation("confirmed must be true for a correction write")
        actor = str(payload.get("actor") or "").strip()
        reason = str(payload.get("reason") or "").strip()
        evidence = payload.get("confirmation_evidence")
        recorded_at = payload.get("recorded_at")
        if not actor or not reason or not evidence or not recorded_at:
            raise validation("actor, reason, non-empty evidence and recorded_at are required")
        _aware(recorded_at, field="recorded_at")

        def apply_confirmation():
            authorized_scope = _scope(payload.get("scope"))
            artifact = None
            if payload.get("preview_token"):
                artifact = self._decode_preview(payload["preview_token"])
            elif payload.get("proposal_id") in self._preview_artifacts:
                artifact = self._preview_artifacts[payload["proposal_id"]]
            if artifact is not None:
                if artifact.get("financial_scope") != authorized_scope:
                    raise not_found("proposal not found")
                supplied = payload.get("preview_fingerprint")
                if supplied and supplied != artifact.get("proposal_fingerprint"):
                    raise conflict("preview fingerprint does not match confirmation payload")
                if self._preview_was_confirmed(
                        artifact["proposal_fingerprint"], "CORRECTION_CONFIRM"):
                    raise correction_target_conflict(
                        "correction target changed after preview issuance")
                self._assert_target_version(artifact)
                proposal_id = self._materialize_preview(
                    artifact, recorded_at=_aware(recorded_at, field="recorded_at"))["id"]
            else:
                proposal_id = payload.get("proposal_id")
                if proposal_id is None:
                    raise validation("proposal_id or preview_token is required")
                if self.corrections.get(proposal_id).get("scope") != authorized_scope:
                    raise not_found("proposal not found")
            return self.corrections.confirm(
                proposal_id, confirmed=True, actor=actor,
                feedback_mode=payload.get("feedback_mode", "ONE_TIME"),
                recorded_at=recorded_at, reason=reason,
                confirmation_evidence=evidence)

        try:
            return self._confirm_with_idempotency(
                operation="CORRECTION_CONFIRM", key=idempotency_key, payload=payload,
                fn=apply_confirmation)
        except ApiServiceError:
            raise
        except TargetStateConflict as exc:
            raise correction_target_conflict(
                str(exc), expected_target_version=exc.expected,
                current_target_version=exc.current) from exc
        except ValueError as exc:
            text_value = str(exc)
            if "不存在" in text_value or "not found" in text_value.lower():
                raise not_found(text_value) from exc
            raise conflict(text_value) from exc

    def reversal_confirm(self, payload: dict[str, Any], *, idempotency_key: str | None) -> dict[str, Any]:
        if not payload.get("confirmed"):
            raise validation("confirmed must be true for a reversal write")
        actor = str(payload.get("actor") or "").strip()
        evidence = payload.get("confirmation_evidence")
        recorded_at = payload.get("recorded_at")
        if not actor or not evidence or not recorded_at:
            raise validation("actor, non-empty evidence and recorded_at are required")
        _aware(recorded_at, field="recorded_at")

        def apply_reversal():
            authorized_scope = _scope(payload.get("scope"))
            artifact = None
            if payload.get("preview_token"):
                artifact = self._decode_preview(payload["preview_token"])
            elif payload.get("proposal_id") in self._preview_artifacts:
                artifact = self._preview_artifacts[payload["proposal_id"]]
            if artifact is not None:
                if artifact.get("financial_scope") != authorized_scope:
                    raise not_found("proposal not found")
                supplied = payload.get("preview_fingerprint")
                if supplied and supplied != artifact.get("proposal_fingerprint"):
                    raise conflict("preview fingerprint does not match reversal confirmation")
                if self._preview_was_confirmed(
                        artifact["proposal_fingerprint"], "REVERSAL_CONFIRM"):
                    raise correction_target_conflict(
                        "reversal target changed after preview issuance")
                self._assert_target_version(artifact)
                proposal = self._materialize_reversal_preview(
                    artifact, recorded_at=_aware(recorded_at, field="recorded_at"))
                proposal_id = proposal["id"]
            else:
                proposal_id = payload.get("proposal_id")
                if proposal_id is None:
                    raise validation("proposal_id or preview_token is required")
                proposal = self.corrections.get(proposal_id)
                if proposal.get("scope") != authorized_scope:
                    raise not_found("proposal not found")
            if proposal.get("proposal_type") == "POSITION_REVERSAL":
                return self.corrections.confirm_position_reversal(
                    proposal_id, confirmed=True, actor=actor,
                    recorded_at=recorded_at, confirmation_evidence=evidence)
            return self.corrections.confirm_reversal(
                proposal_id, confirmed=True, actor=actor,
                recorded_at=recorded_at, confirmation_evidence=evidence)

        try:
            result = self._confirm_with_idempotency(
                operation="REVERSAL_CONFIRM", key=idempotency_key, payload=payload,
                fn=apply_reversal)
            proposal = result.get("proposal", {})
            if proposal.get("state") == "REVIEW_REQUIRED":
                result["status"] = "REVIEW_REQUIRED"
            return result
        except ApiServiceError:
            raise
        except ValueError as exc:
            text_value = str(exc)
            if "不存在" in text_value or "not found" in text_value.lower():
                raise not_found(text_value) from exc
            raise conflict(text_value) from exc
