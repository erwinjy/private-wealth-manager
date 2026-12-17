"""Household-scoped operational account maintenance, not accounting truth.

Only names/aliases/notes are editable. Ownership, currency and financial history
are never rewritten by this adapter. Existing Account/Person/AuditLog are reused.
"""
import hashlib
import json
from sqlalchemy import select
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.s10_services import _instant, _key, _required
from src.models.entities import Account, AuditLog, Person
from src.services.ledger import LedgerService
from src.application.services.client_transactions import confirmed_transaction


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':')).encode()).hexdigest()


class ClientAccountsService:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def identity(identity):
        if not isinstance(identity, dict) or any(not identity.get(k) for k in
                                               ('household_id', 'financial_scope', 'user_id')):
            raise LookupError('authenticated household required')
        return identity

    @staticmethod
    def query(scope):
        return select(Account).join(Person, Account.owner_id == Person.id).where(Person.scope == scope)

    @staticmethod
    def item(account, scope):
        value = {'id': account.id, 'name': account.name, 'alias': account.alias,
                'platform': account.platform, 'institution_type': account.institution_type,
                'account_type': account.account_type, 'currency': account.currency,
                'owner_id': account.owner_id, 'active': account.active, 'note': account.note,
                'scope': scope, 'quality': 'UNKNOWN',
                'semantics': 'CURRENT_OPERATIONAL_METADATA_NOT_BALANCE_OR_HISTORICAL_TRUTH'}
        return {**value, 'metadata_fingerprint': digest(value)}

    def accounts(self, *, identity, cursor=0, limit=50, account_id=None):
        identity = self.identity(identity)
        if type(cursor) is not int or cursor < 0 or type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('bounded account page required')
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
            query = self.query(identity['financial_scope'])
            if account_id is not None:
                account = session.scalar(query.where(Account.id == account_id).limit(1))
                if account is None:
                    raise LookupError('account unavailable')
                return self.item(account, identity['financial_scope'])
            rows = session.scalars(query.where(Account.id > cursor).order_by(Account.id).limit(limit + 1)).all()
            return {'items': [self.item(row, identity['financial_scope']) for row in rows[:limit]],
                    'next_cursor': rows[limit - 1].id if len(rows) > limit else None}

    def normalized(self, identity, intent):
        identity = self.identity(identity)
        value = {key: intent[key] for key in ('operation', 'account_id', 'owner_id', 'platform',
                                             'institution_type', 'account_type', 'currency', 'expected_state')}
        for key in ('name', 'reason', 'source_reference'):
            value[key] = _required(intent[key], key)
        for key in ('alias', 'note'):
            value[key] = str(intent[key]).strip()
        value.update(recorded_at=_instant(intent['recorded_at'], 'recorded_at'),
                     idempotency_key=_key(intent['idempotency_key'], 'idempotency_key'),
                     household_id=identity['household_id'], scope=identity['financial_scope'],
                     actor=identity['user_id'])
        if value['operation'] == 'CREATE':
            if value['account_id'] is not None or value['expected_state'] is not None or type(value['owner_id']) is not int:
                raise ValueError('new account requires an explicit owner and no existing target')
            for key in ('platform', 'institution_type', 'account_type', 'currency'):
                value[key] = _required(value[key], key)
            LedgerService.validate_account(value['platform'], value['institution_type'], value['currency'])
        elif value['operation'] == 'RENAME':
            if type(value['account_id']) is not int or not value['expected_state']:
                raise ValueError('existing account and matching state required')
            if any(value[key] is not None for key in ('owner_id', 'platform', 'institution_type', 'account_type', 'currency')):
                raise ValueError('ownership/currency/type changes are not supported by metadata maintenance')
        else:
            raise ValueError('unsupported account operation')
        return value, digest(value)

    def validate_target(self, session, identity, value):
        if value['operation'] == 'CREATE':
            owner = session.scalar(select(Person).where(Person.id == value['owner_id'],
                Person.scope == value['scope'], Person.active.is_(True), Person.kind == 'HOUSEHOLD_MEMBER').limit(1))
            if owner is None:
                raise LookupError('household account owner unavailable')
            return None
        target = session.scalar(self.query(value['scope']).where(Account.id == value['account_id']).limit(1))
        if target is None:
            raise LookupError('account unavailable')
        if self.item(target, value['scope'])['metadata_fingerprint'] != value['expected_state']:
            raise ValueError('ACCOUNT_METADATA_CHANGED_REVIEW_REQUIRED')
        return target

    def preview(self, *, identity, intent):
        value, fingerprint = self.normalized(identity, intent)
        with self.db.session() as session:
            ClientFirstMemberService.binding(session, identity)
            self.validate_target(session, identity, value)
        return {'fingerprint': fingerprint, 'operation': value['operation'],
                'is_financial_truth': False, 'quality': 'MANUAL_CONFIRMED'}

    def confirm(self, *, identity, intent, fingerprint, explicit_confirmation):
        value, expected = self.normalized(identity, intent)
        if explicit_confirmation is not True or fingerprint != expected:
            raise ValueError('EXPLICIT_MATCHING_PREVIEW_CONFIRMATION_REQUIRED')
        action = 'CLIENT_ACCOUNT:' + digest([value['household_id'], value['idempotency_key']])
        with confirmed_transaction(self.db) as session:
            ClientFirstMemberService.binding(session, identity, lock=True)
            audit = session.scalar(select(AuditLog).where(AuditLog.action == action).limit(1))
            if audit is not None:
                proof = json.loads(audit.payload)
                if proof['fingerprint'] != expected or proof['intent'] != value:
                    raise ValueError('IDEMPOTENCY_CONFLICT')
                # A replay returns the original result; it never overwrites later metadata.
                return {**proof['result'], 'replayed': True}
            target = self.validate_target(session, identity, value)
            before = self.item(target, value['scope']) if target else None
            if target is None:
                target = Account(name=value['name'], alias=value['alias'] or None, note=value['note'],
                    platform=value['platform'], institution_type=value['institution_type'],
                    account_type=value['account_type'], currency=value['currency'], owner_id=value['owner_id'], active=True)
                session.add(target)
            else:
                target.name, target.alias, target.note = value['name'], value['alias'] or None, value['note']
            session.flush()
            result = {'account_id': target.id, 'is_financial_truth': False,
                      'quality': 'MANUAL_CONFIRMED', 'replayed': False}
            session.add(AuditLog(action=action, payload=json.dumps({'intent': value, 'fingerprint': expected,
                'before': before, 'after': self.item(target, value['scope']), 'result': result}, ensure_ascii=False, sort_keys=True)))
            return result
