"""Point-in-time anchors and source reconciliation without synthetic postings."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import hashlib
import json

from sqlalchemy import select

from src.models.entities import BalanceAnchor, SourceReconciliationBridge, AuditLog
from src.services.general_ledger import canonical_json
from src.services.ledger import decimal_value


def _aware(value):
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("evidence timestamp must include a timezone")
    return parsed


def _sha256(value):
    value = str(value).lower()
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError("source_hash must be a SHA256 hex digest")
    return value


class BalanceAnchorService:
    def __init__(self, db):
        self.db = db

    def add(self, *, account_id, as_of, amount, currency, source, source_hash,
            quality, confidence, locator, anchor_type="BALANCE", scope="personal",
            point_in_time_only=True, confirmed=False):
        if not confirmed:
            raise ValueError("explicit confirmation is required for a balance anchor")
        if isinstance(amount, float) or isinstance(confidence, float):
            raise ValueError("financial evidence must not use float")
        amount = decimal_value(amount, nonnegative=True)
        confidence = decimal_value(confidence, nonnegative=True)
        if amount is None or confidence is None or confidence > 1:
            raise ValueError("invalid anchor amount or confidence")
        if point_in_time_only is not True:
            raise ValueError("balance anchors must remain point-in-time bounded")
        _aware(as_of)
        source_hash = _sha256(source_hash)
        if not all(isinstance(value, str) and value.strip() for value in (
                account_id, currency, source, quality, anchor_type, scope)):
            raise ValueError("balance anchor identity fields are required")
        locator_json = canonical_json(locator)
        with self.db.session() as session:
            existing = session.scalar(select(BalanceAnchor).where(
                BalanceAnchor.scope == scope,
                BalanceAnchor.account_id == account_id,
                BalanceAnchor.as_of == str(as_of),
                BalanceAnchor.anchor_type == anchor_type,
                BalanceAnchor.source_hash == source_hash))
            if existing:
                if (existing.amount != amount or existing.currency != currency or
                        existing.locator != locator_json or existing.quality != quality):
                    raise ValueError("balance anchor identity reused with changed evidence")
                return {"anchor_id": existing.id, "duplicate": True}
            row = BalanceAnchor(
                scope=scope, account_id=account_id, as_of=str(as_of),
                anchor_type=anchor_type, amount=amount, currency=currency,
                source=source, source_hash=source_hash, quality=quality,
                confidence=confidence, locator=locator_json, point_in_time_only=True)
            session.add(row); session.flush()
            session.add(AuditLog(action="ADD_BALANCE_ANCHOR", payload=canonical_json({
                "anchor_id": row.id, "account_id": account_id, "as_of": str(as_of),
                "quality": quality, "point_in_time_only": True,
            })))
            return {"anchor_id": row.id, "duplicate": False}

    def exact(self, account_id, as_of, *, scope="personal"):
        with self.db.session() as session:
            rows = session.scalars(select(BalanceAnchor).where(
                BalanceAnchor.scope == scope, BalanceAnchor.account_id == account_id,
                BalanceAnchor.as_of == str(as_of)).order_by(BalanceAnchor.id)).all()
            return rows

    def reconcile_at(self, account_id, as_of, *, currency="CNY", scope="personal"):
        exact = [row for row in self.exact(account_id, as_of, scope=scope)
                 if row.currency == currency]
        if exact:
            return {"status": "ANCHORED", "as_of": str(as_of),
                    "anchor_ids": [row.id for row in exact]}
        with self.db.session() as session:
            prior = session.scalar(select(BalanceAnchor).where(
                BalanceAnchor.scope == scope, BalanceAnchor.account_id == account_id,
                BalanceAnchor.currency == currency,
                BalanceAnchor.as_of < str(as_of)).order_by(BalanceAnchor.as_of.desc()).limit(1))
        if prior:
            return {"status": "POINT_IN_TIME_GAP", "requested_as_of": str(as_of),
                    "bounded_anchor_id": prior.id, "bounded_as_of": prior.as_of,
                    "amount_not_carried_forward": str(prior.amount)}
        return {"status": "BALANCE_EVIDENCE_GAP", "requested_as_of": str(as_of)}


class SourceReconciliationService:
    def __init__(self, db):
        self.db = db

    def bridge(self, *, account_id, manual_value, manual_as_of, manual_source_hash,
               official_value, official_as_of, official_source_hash,
               intervening_events, source_authority, scope="personal"):
        for value in (manual_value, official_value):
            if isinstance(value, float):
                raise ValueError("source values must not use float")
        manual = decimal_value(manual_value, nonnegative=True)
        official = decimal_value(official_value, nonnegative=True)
        _aware(manual_as_of); _aware(official_as_of)
        manual_hash = _sha256(manual_source_hash)
        official_hash = _sha256(official_source_hash)
        delta = Decimal(0)
        event_ids = []
        for item in intervening_events:
            when = _aware(item["as_of"])
            if not (_aware(manual_as_of) < when <= _aware(official_as_of)):
                raise ValueError("intervening event is outside the source time bridge")
            amount = decimal_value(item["amount"], nonnegative=True)
            if isinstance(item["amount"], float) or item.get("direction") not in {-1, 1}:
                raise ValueError("intervening event requires Decimal amount and signed direction")
            delta += amount * item["direction"]
            event_ids.append(int(item["raw_event_id"]))
        expected = manual + delta
        status = "SOURCE_TIME_DIFFERENCE_RESOLVED" if expected == official else "REVIEW_REQUIRED"
        explanation = ("dated source events bridge both balances exactly" if expected == official
                       else "available dated source events do not explain the source difference")
        body = {
            "account_id": account_id, "manual_as_of": str(manual_as_of),
            "official_as_of": str(official_as_of), "manual_source_hash": manual_hash,
            "official_source_hash": official_hash, "event_ids": event_ids,
        }
        bridge_key = hashlib.sha256(canonical_json(body).encode()).hexdigest()
        with self.db.session() as session:
            old = session.scalar(select(SourceReconciliationBridge).where(
                SourceReconciliationBridge.scope == scope,
                SourceReconciliationBridge.bridge_key == bridge_key))
            if old:
                return {"bridge_id": old.id, "status": old.status, "duplicate": True}
            row = SourceReconciliationBridge(
                scope=scope, bridge_key=bridge_key, account_id=account_id,
                manual_value=manual, manual_as_of=str(manual_as_of),
                manual_source_hash=manual_hash, official_value=official,
                official_as_of=str(official_as_of), official_source_hash=official_hash,
                difference=official - expected,
                intervening_event_ids=json.dumps(event_ids, separators=(",", ":")),
                source_authority=source_authority, status=status, explanation=explanation)
            session.add(row); session.flush()
            session.add(AuditLog(action="SOURCE_RECONCILIATION_BRIDGE", payload=canonical_json({
                "bridge_id": row.id, "status": status, "difference": str(row.difference),
            })))
            return {"bridge_id": row.id, "status": status,
                    "difference": row.difference, "duplicate": False}
