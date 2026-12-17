"""Explicit whole-portfolio source evidence, never a ledger import.

Uses the existing immutable Schema-14 portfolio evidence tables. No account is
created/inferred, no journal is posted and classifications remain ESTIMATED.
The inherited SQLite backup/import path is deliberately not called.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
import json

from sqlalchemy import select
from src.application.services.client_accounts import digest
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.client_inbox import ClientInboxService
from src.application.services.client_transactions import confirmed_transaction
from src.models.entities import AuditLog, PortfolioSnapshotEvidence, PortfolioSnapshotImportEvent
from src.services.portfolio_snapshot import PortfolioSnapshotService
from src.services.statement_ingestion import file_sha256


def bounded_source(path):
    if path.stat().st_size > 1024 * 1024:
        raise ValueError('PORTFOLIO_PAYLOAD_LIMIT_REVIEW_REQUIRED')
    # Fail before inherited normalization on nonstandard NaN/Infinity/duplicates.
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError('DUPLICATE_JSON_KEY')
            value[key] = item
        return value
    def constant(_):
        raise ValueError('NONFINITE_JSON_NUMBER')
    source = json.loads(path.read_text(encoding='utf-8-sig'), parse_float=Decimal,
                        parse_constant=constant, object_pairs_hook=pairs)
    nodes = 0
    def visit(value, depth=0):
        nonlocal nodes
        nodes += 1
        if depth > 20 or nodes > 20000:
            raise ValueError('PORTFOLIO_HIERARCHY_LIMIT')
        if isinstance(value, dict):
            for child in value.values(): visit(child, depth + 1)
        elif isinstance(value, list):
            for child in value: visit(child, depth + 1)
        elif isinstance(value, Decimal) and not value.is_finite():
            raise ValueError('NONFINITE_JSON_NUMBER')
    visit(source)
    payload = PortfolioSnapshotService.load(path)
    if date.fromisoformat(payload['snapshot_date']).isoformat() != payload['snapshot_date']:
        raise ValueError('INVALID_SNAPSHOT_DATE')
    accounts = payload['accounts']
    if len(accounts) > 100:
        raise ValueError('PORTFOLIO_ACCOUNT_LIMIT')
    count = 0
    def amount(value):
        try:
            if value is None or isinstance(value, bool): raise ValueError('MISSING_AMOUNT')
            result = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError('INVALID_AMOUNT') from exc
        if not result.is_finite() or result < 0:
            raise ValueError('INVALID_AMOUNT')
        return result
    for account in accounts:
        count += len(account['items'])
        for item in account['items']:
            children = item.get('subitems') or []
            if not isinstance(children, list): raise ValueError('INVALID_CHILDREN')
            count += len(children)
            if children and sum((amount(c.get('value_cny')) for c in children), Decimal(0)) != amount(item['value_cny']):
                raise ValueError('CHILD_TOTAL_MISMATCH')
            for product in children or [item]:
                look = product.get('lookthrough_value_cny') or {}
                if not isinstance(look, dict): raise ValueError('INVALID_LOOKTHROUGH')
                values = [amount(v) for v in look.values()]
                if values and sum(values, Decimal(0)) != amount(product['value_cny']):
                    raise ValueError('LOOKTHROUGH_TOTAL_MISMATCH')
        # Reuse existing conservation validation without invoking ledger.confirm.
        PortfolioSnapshotService._flatten(account)
    if count > 1000: raise ValueError('PORTFOLIO_PRODUCT_LIMIT')
    return payload, count


class ClientPortfolioSourceService:
    def __init__(self, db):
        self.db = db
        self.inbox = ClientInboxService(db)

    def projection(self, session, identity, value):
        receipt = self.inbox.receipt(session, identity, value['item_id'])
        path, metadata = self.inbox.path(receipt)
        if metadata['mime_type'] != 'application/json': raise ValueError('JSON_SOURCE_REQUIRED')
        payload, count = bounded_source(path)
        if file_sha256(path) != receipt.source_path_or_hash:
            raise ValueError('SOURCE_CHANGED_DURING_PREVIEW')
        result = {'item_id': receipt.id, 'source_file_sha256': receipt.source_path_or_hash,
                  'snapshot_date': payload['snapshot_date'], 'currency': 'CNY',
                  'portfolio_total': format(payload['portfolio_total_cny'], 'f'),
                  'account_count': len(payload['accounts']), 'product_count': count,
                  'status': 'REVIEW_REQUIRED', 'classification_status': 'ESTIMATED',
                  'date_precision': 'DAY', 'writes_database': False, 'auto_posted': False,
                  'is_financial_truth': False}
        return path, payload, {**result, 'fingerprint': digest({
            'contract': 'CLIENT_PORTFOLIO_SOURCE_V1', 'intent': value, 'projection': result})}

    def preview(self, *, identity, intent):
        value = self.inbox.normalized(identity, intent)
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
            return self.projection(session, identity, value)[2]

    def confirm(self, *, identity, intent, fingerprint, explicit_confirmation, confirm_household_source):
        value = self.inbox.normalized(identity, intent)
        if explicit_confirmation is not True or confirm_household_source is not True:
            raise ValueError('EXPLICIT_HOUSEHOLD_SOURCE_CONFIRMATION_REQUIRED')
        action = 'CLIENT_PORTFOLIO_SOURCE:' + digest([value['household_id'], value['idempotency_key']])
        with confirmed_transaction(self.db) as session:
            ClientFirstMemberService.binding(session, identity, lock=True)
            self.inbox.receipt(session, identity, value['item_id'])
            prior = session.scalar(select(AuditLog).where(AuditLog.action == action).limit(1))
            if prior is not None:
                proof = json.loads(prior.payload)
                if proof['intent'] != value or proof['fingerprint'] != fingerprint:
                    raise ValueError('IDEMPOTENCY_CONFLICT')
                return {**proof['result'], 'replayed': True}
            path, payload, preview = self.projection(session, identity, value)
            if preview['fingerprint'] != fingerprint: raise ValueError('PREVIEW_CHANGED_REVIEW_REQUIRED')
            existing = session.scalar(select(PortfolioSnapshotEvidence).where(
                PortfolioSnapshotEvidence.scope == value['scope'],
                PortfolioSnapshotEvidence.snapshot_date == payload['snapshot_date'],
                PortfolioSnapshotEvidence.payload_digest == preview['source_file_sha256']).limit(1))
            duplicate = existing is not None
            if existing is not None:
                # Never claim a partial/mismatched historical import is a replay.
                creation = session.scalar(select(PortfolioSnapshotImportEvent).where(
                    PortfolioSnapshotImportEvent.evidence_id == existing.id,
                    PortfolioSnapshotImportEvent.action == 'CLIENT_SOURCE_CONFIRMED').limit(1))
                if (creation is None or existing.source_file_sha256 != preview['source_file_sha256']
                        or existing.portfolio_total != payload['portfolio_total_cny']):
                    raise ValueError('PARTIAL_SOURCE_HISTORY_REVIEW_REQUIRED')
            else:
                normalized = {k: v for k, v in payload.items() if not k.startswith('_')}
                existing = PortfolioSnapshotEvidence(scope=value['scope'], snapshot_date=payload['snapshot_date'],
                    currency='CNY', portfolio_total=payload['portfolio_total_cny'], source_type='USER_JSON',
                    # Confirmation authenticates the source, not its monetary
                    # quality. In particular value_estimate/pending holdings
                    # must never inherit VERIFIED/USER_CONFIRMED amounts.
                    totals_status='ESTIMATED', classification_status='ESTIMATED', confidence='UNKNOWN',
                    payload_digest=preview['source_file_sha256'],
                    payload_json=json.dumps(normalized, sort_keys=True, ensure_ascii=False, default=str),
                    source_schema_version=payload['_source_schema_version'],
                    source_file_sha256=preview['source_file_sha256'], source_reference=value['source_reference'],
                    original_payload_json=payload['_original_payload_json'], created_at=value['recorded_at'])
                session.add(existing); session.flush()
                session.add(PortfolioSnapshotImportEvent(evidence_id=existing.id, action='CLIENT_SOURCE_CONFIRMED',
                    payload=json.dumps({'intent': value, 'fingerprint': fingerprint,
                        'date_precision': 'DAY', 'is_financial_truth': False}, sort_keys=True),
                    created_at=value['recorded_at']))
            if file_sha256(path) != preview['source_file_sha256']:
                raise ValueError('SOURCE_CHANGED_DURING_CONFIRMATION')
            result = {'source_evidence_id': existing.id, 'duplicate': duplicate, 'replayed': duplicate,
                      'status': 'SOURCE_EVIDENCE_CONFIRMED', 'classification_status': 'ESTIMATED',
                      'is_financial_truth': False, 'auto_posted': False,
                      'canonical_event_count': 0, 'ledger_entry_count': 0}
            session.add(AuditLog(action=action, payload=json.dumps({'intent': value,
                'fingerprint': fingerprint, 'result': result}, sort_keys=True), created_at=value['recorded_at']))
            return result
