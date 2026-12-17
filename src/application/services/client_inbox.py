"""Scoped receipt preview / explicitly confirmed PDF source ingestion.

Reuses the audited statement ingestion pipeline; no ledger rules, OCR, source
rewrites or automatic posting live here. JSON supports the existing exact
portfolio preview only: its SQLite-only restore workflow is not used on NAS.
"""
import hashlib
import json
from pathlib import Path
from sqlalchemy import select
from src.application.services.client_accounts import ClientAccountsService, digest
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.s10_services import _instant, _key, _required
from src.models.entities import Account, AuditLog, ImportRecord, Person
from src.services.statement_ingestion import StatementIngestionService, file_sha256
from src.services.portfolio_snapshot import PortfolioSnapshotService
from src.application.services.client_transactions import confirmed_transaction

class ClientInboxService:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def query(scope):
        return select(ImportRecord).join(Account, ImportRecord.account_id == Account.id).join(
            Person, Account.owner_id == Person.id).where(Person.scope == scope, ImportRecord.source_type == 's05_inbox')

    def receipt(self, session, identity, item_id):
        row = session.scalar(self.query(identity['financial_scope']).where(ImportRecord.id == item_id).limit(1))
        if row is None:
            raise LookupError('receipt unavailable')
        return row

    def path(self, row):
        metadata = json.loads(row.raw_json)
        root = Path(self.db.storage_root if hasattr(self.db, 'storage_root') else self.db.path.parent) / 'imports'
        path = Path(metadata['source_path'])
        if path.is_symlink() or not path.is_file() or path.parent.resolve() != root.resolve():
            raise ValueError('SOURCE_STORAGE_IDENTITY_MISMATCH')
        if any(p.is_symlink() for p in (root, root.parent)):
            raise ValueError('SOURCE_STORAGE_SYMLINK_REJECTED')
        if not 0 < path.stat().st_size <= 30 * 1024 * 1024:
            raise ValueError('SOURCE_SIZE_INVALID')
        if (file_sha256(path) != row.source_path_or_hash or metadata['content_hash'] != row.source_path_or_hash
                or path.stat().st_size != metadata['size']):
            raise ValueError('SOURCE_HASH_MISMATCH')
        return path, metadata

    def items(self, *, identity, cursor=0, limit=50):
        identity = ClientAccountsService.identity(identity)
        if type(cursor) is not int or cursor < 0 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('bounded receipt page required')
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
            rows = session.scalars(self.query(identity['financial_scope']).where(
                ImportRecord.id > cursor).order_by(ImportRecord.id).limit(limit + 1)).all()
            items = []
            for row in rows[:limit]:
                meta = json.loads(row.raw_json)
                items.append({'item_id': row.id, 'filename_safe': Path(meta['filename']).name,
                    'account_id': row.account_id, 'content_hash': row.source_path_or_hash,
                    'mime_type': meta['mime_type'], 'size': meta['size'], 'received_at': row.parsed_at,
                    'status': row.status})
            return {'items': items, 'next_cursor': rows[limit-1].id if len(rows) > limit else None}

    def normalized(self, identity, intent):
        identity = ClientAccountsService.identity(identity)
        value = {'item_id': intent['item_id'], 'household_id': identity['household_id'],
                 'scope': identity['financial_scope'], 'actor': identity['user_id'],
                 'reason': _required(intent['reason'], 'reason'),
                 'source_reference': _required(intent['source_reference'], 'source_reference'),
                 'recorded_at': _instant(intent['recorded_at'], 'recorded_at'),
                 'idempotency_key': _key(intent['idempotency_key'], 'idempotency_key')}
        return value

    def projection(self, session, identity, value):
        row = self.receipt(session, identity, value['item_id'])
        path, meta = self.path(row)
        account = session.get(Account, row.account_id)
        alias = account.alias or f'ACCOUNT:{account.id}'
        if meta['mime_type'] == 'application/pdf':
            summary = StatementIngestionService(self.db).preview(path, source_id=f'INBOX:{row.id}', account_alias=alias)
            result = {'kind': 'STATEMENT_PDF', 'record_count': summary['record_count'],
                      'balance_anchor_count': summary['balance_anchor_count'],
                      'status': summary['status'], 'diagnostics': summary['diagnostics'],
                      'adapter': summary['adapter'], 'confirmation_supported': True}
        elif meta['mime_type'] == 'application/json':
            summary = PortfolioSnapshotService.preview(path)
            result = {'kind': 'PORTFOLIO_JSON', 'record_count': summary['account_count'], 'balance_anchor_count': 0,
                      'status': 'REVIEW_REQUIRED', 'adapter': 'PORTFOLIO_JSON', 'confirmation_supported': False,
                      'diagnostics': ['JSON_PREVIEW_ONLY: NAS-safe confirmed portfolio import is not yet supported.']}
        else:
            raise ValueError('UNSUPPORTED_SOURCE_FORMAT: only supported statement PDFs / portfolio JSON can be previewed')
        if file_sha256(path) != row.source_path_or_hash:
            raise ValueError('SOURCE_CHANGED_DURING_PREVIEW')
        bound = {**value, 'account_id': row.account_id, 'account_alias': alias,
                 'source_file_sha256': row.source_path_or_hash, 'projection': result}
        return path, {**result, 'item_id': row.id, 'source_file_sha256': row.source_path_or_hash,
                      'fingerprint': digest(bound), 'writes_database': False, 'auto_posted': False}

    def preview(self, *, identity, intent):
        value = self.normalized(identity, intent)
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
            return self.projection(session, identity, value)[1]

    def confirm(self, *, identity, intent, fingerprint, explicit_confirmation, confirm_balance_anchors):
        value = self.normalized(identity, intent)
        if explicit_confirmation is not True:
            raise ValueError('EXPLICIT_CONFIRMATION_REQUIRED')
        action = 'CLIENT_INBOX:' + digest([value['household_id'], value['idempotency_key']])
        with confirmed_transaction(self.db) as session:
            ClientFirstMemberService.binding(session, identity, lock=True)
            # Receipt ownership is checked even on idempotent replay.
            row = self.receipt(session, identity, value['item_id'])
            audit = session.scalar(select(AuditLog).where(AuditLog.action == action).limit(1))
            if audit is not None:
                proof = json.loads(audit.payload)
                if (proof['intent'] != value or proof['fingerprint'] != fingerprint
                        or proof['confirm_balance_anchors'] != confirm_balance_anchors):
                    raise ValueError('IDEMPOTENCY_CONFLICT')
                return {**proof['result'], 'replayed': True}
            path, projection = self.projection(session, identity, value)
            if projection['fingerprint'] != fingerprint:
                raise ValueError('PREVIEW_CHANGED_REVIEW_REQUIRED')
            if not projection['confirmation_supported']:
                raise ValueError('UNSUPPORTED_CONFIRMATION_CAPABILITY')
            if projection['balance_anchor_count'] and confirm_balance_anchors is not True:
                raise ValueError('EXPLICIT_BALANCE_ANCHOR_CONFIRMATION_REQUIRED')
            account = session.get(Account, row.account_id)
            result = StatementIngestionService(self.db).import_file(path, source_id=f'INBOX:{row.id}',
                account_alias=account.alias or f'ACCOUNT:{account.id}', scope=value['scope'], confirmed=True)
            if file_sha256(path) != row.source_path_or_hash:
                raise ValueError('SOURCE_CHANGED_DURING_CONFIRMATION')
            result = {**result, 'replayed': result['duplicate'], 'auto_posted': False,
                      'balance_anchor_count': projection['balance_anchor_count']}
            session.add(AuditLog(action=action, payload=json.dumps({'intent': value, 'fingerprint': fingerprint,
                'confirm_balance_anchors': confirm_balance_anchors, 'result': result}, sort_keys=True, ensure_ascii=False)))
            return result
