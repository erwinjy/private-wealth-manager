"""Source-preserving ingestion and balanced postings. No network or LLM dependency.

Identity must be a provider-independent reference verified by a parser or the user.
No amount/time heuristic silently merges transactions. Without a shared reference,
evidence remains REVIEW_REQUIRED and does not create a second consumption entry.
"""
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from src.models.entities import (CanonicalTransaction, TransactionSource, JournalEntry,
                                 JournalLine, AuditLog)
from src.services.ledger import decimal_value

RULE_VERSION = 'accounting-1'
EVENTS = {
    'INCOME', 'CASH_EXPENSE', 'CARD_EXPENSE', 'CARD_REPAYMENT',
    'CASH_REFUND', 'CARD_REFUND', 'TRANSFER', 'FUND_PURCHASE',
    'DIVIDEND', 'INTEREST', 'OPENING_ASSET', 'OPENING_LIABILITY',
    'EXPENSE', 'INTERNAL_TRANSFER', 'RECEIVABLE_CREATE',
    'RECEIVABLE_SETTLEMENT', 'PAYABLE_CREATE', 'PAYABLE_SETTLEMENT',
    'PROXY_PURCHASE', 'SPLIT_EXPENSE', 'INVESTMENT_BUY', 'INVESTMENT_SELL',
    'DEBT_BORROW', 'DEBT_REPAYMENT', 'CREDIT_CARD_PURCHASE',
    'CREDIT_CARD_REPAYMENT', 'REFUND', 'FEE', 'FIXED_ASSET_PURCHASE',
    'ASSET_REVALUATION_GAIN', 'ASSET_REVALUATION_LOSS',
    'FIXED_ASSET_DISPOSAL_GAIN', 'FIXED_ASSET_DISPOSAL_LOSS', 'UNKNOWN', 'UNCLASSIFIED',
    'CORRECTION_RECLASSIFICATION', 'CORRECTION_REVERSAL',
}


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def recorded_timestamp(value=None):
    """Return one explicit UTC knowledge/recording timestamp."""
    if value is None:
        raise ValueError('Explicit recording timestamp is required')
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError('Recording timestamp must include timezone')
    return parsed.astimezone(timezone.utc).isoformat()


def _begin_sqlite_immediate_if_needed(session):
    """Acquire SQLite's eager write lock only for standalone SQLite sessions."""
    if session.info.get('pwm_atomic'):
        return
    if session.get_bind().dialect.name == 'sqlite':
        session.connection().exec_driver_sql('BEGIN IMMEDIATE')


def normalize_event(event):
    # Whitelist fields: credentials and arbitrary original message bodies are never stored here.
    kind = event['event_type']
    if kind not in EVENTS:
        raise ValueError('Unsupported accounting event')
    amount = decimal_value(event['amount'], nonnegative=True)
    if amount is None or amount <= 0:
        raise ValueError('Positive event amount required')
    currency = event['currency']
    if currency not in {'CNY', 'USD', 'HKD', 'EUR', 'JPY', 'GBP', 'AUD', 'CAD', 'SGD'}:
        raise ValueError('Unsupported currency')
    occurred = datetime.fromisoformat(event['occurred_at'])
    if occurred.tzinfo is None:
        raise ValueError('Event timestamp must include timezone')
    return dict(event_type=kind, amount=format(amount.normalize(), 'f'), currency=currency,
                occurred_at=occurred.astimezone(timezone.utc).isoformat(),
                merchant=str(event.get('merchant', '')).strip())


class GeneralLedger:
    def __init__(self, db):
        self.db = db

    def ingest(self, scope, provider, message_id, event, shared_reference=None, *,
               reference_verified=True, recorded_at=None, source_payload_hash=None):
        """Atomic retry-safe collection. Conflicting messages are retained for review.

        A shared reference has a namespace (e.g. alipay:trade-id), not an unqualified
        bank order number. Timestamp/merchant differences are kept in source evidence.
        """
        if not all(isinstance(v, str) and v.strip() for v in (scope, provider, message_id)):
            raise ValueError('Scope, provider and message id are required')
        normalized = normalize_event(event)
        # Pre-S03 import callers did not carry a separate knowledge timestamp.
        # Preserve their deterministic compatibility without consulting the
        # machine clock; audited correction paths always pass recorded_at.
        knowledge_time = recorded_timestamp(
            recorded_at if recorded_at is not None else normalized['occurred_at'])
        payload = canonical_json(normalized)
        normalized_digest = hashlib.sha256(payload.encode()).hexdigest()
        if source_payload_hash is None:
            digest = normalized_digest
        else:
            digest = str(source_payload_hash).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError('Source payload hash must be a lowercase SHA256 hex digest')
        if shared_reference is not None and (not isinstance(shared_reference, str) or ':' not in shared_reference):
            raise ValueError('Shared reference requires a namespace')
        with self.db.session() as s:
            # Serializes match + insert across collector threads/processes on SQLite.
            _begin_sqlite_immediate_if_needed(s)
            old = s.scalar(select(TransactionSource).where(TransactionSource.scope == scope,
                TransactionSource.provider == provider, TransactionSource.message_id == message_id))
            if old:
                if old.payload_hash != digest:
                    raise ValueError('Source identity reused with changed content')
                if old.normalized_json != payload:
                    raise ValueError('Source identity reused with changed normalized content')
                return dict(source_id=old.id, transaction_id=old.transaction_id, status=old.status)
            tx = None
            status = 'REVIEW_REQUIRED'
            if shared_reference:
                tx = s.scalar(select(CanonicalTransaction).where(CanonicalTransaction.scope == scope,
                    CanonicalTransaction.identity == shared_reference))
                if tx is None:
                    tx = CanonicalTransaction(scope=scope, identity=shared_reference,
                        **(normalized | {
                            'amount': Decimal(normalized['amount']),
                            'effective_at': normalized['occurred_at'],
                            'recorded_at': knowledge_time,
                            'temporal_quality': 'EXPLICIT_BITEMPORAL',
                        }))
                    s.add(tx); s.flush()
                    status = 'LINKED'
                elif tx.amount == Decimal(normalized['amount']) and tx.currency == normalized['currency']:
                    compatible={tx.event_type,normalized['event_type']}
                    if len(compatible)==1 or compatible in ({'CASH_EXPENSE','CARD_EXPENSE'},{'CASH_REFUND','CARD_REFUND'}):
                        # A card email supplies the funding account missing from a wallet notification.
                        # Upgrade only before posting; all source evidence remains attached.
                        if tx.status=='PENDING' and normalized['event_type'] in {'CARD_EXPENSE','CARD_REFUND'}:
                            tx.event_type=normalized['event_type']
                        status = 'LINKED' if reference_verified else 'REVIEW_REQUIRED'
                if tx is not None and not reference_verified:
                    status = 'REVIEW_REQUIRED'
                # A conflicting source keeps a candidate link but never changes the fact.
            source = TransactionSource(scope=scope, provider=provider, message_id=message_id,
                transaction_id=tx.id if tx else None, payload_hash=digest,
                normalized_json=payload, status=status, received_at=knowledge_time)
            s.add(source); s.flush()
            s.add(AuditLog(action='IMPORT', payload=canonical_json(dict(source_id=source.id,
                transaction_id=source.transaction_id, status=status))))
            return dict(source_id=source.id, transaction_id=source.transaction_id, status=status)

    def approve_transaction(self, transaction_id):
        """User accepts a review-only correlation after inspecting every source."""
        with self.db.session() as s:
            _begin_sqlite_immediate_if_needed(s)
            tx=s.get(CanonicalTransaction,transaction_id)
            if not tx:raise ValueError('Transaction not found')
            sources=s.scalars(select(TransactionSource).where(TransactionSource.transaction_id==tx.id)).all()
            if not sources:raise ValueError('No evidence to approve')
            for source in sources:source.status='LINKED'
            s.add(AuditLog(action='RECONCILIATION',payload=canonical_json(dict(
                transaction_id=tx.id,source_ids=[r.id for r in sources],rule='USER_APPROVED_CORRELATION'))))

    def link_reviewed_source(self, source_id, transaction_id, *, actor='USER',
                             reason='USER_CONFIRMED_MATCH', recorded_at=None):
        """User-confirmed cross-source match; values/kind/currency still must agree."""
        actor = str(actor).strip()
        reason = str(reason).strip()
        if not actor or not reason:
            raise ValueError('Actor and reason are required')
        recorded = recorded_timestamp(recorded_at) if recorded_at is not None else None
        with self.db.session() as s:
            _begin_sqlite_immediate_if_needed(s)
            source = s.get(TransactionSource, source_id)
            tx = s.get(CanonicalTransaction, transaction_id)
            if not source or not tx or source.scope != tx.scope:
                raise ValueError('Missing or cross-scope evidence')
            if source.transaction_id not in (None, tx.id):
                raise ValueError('Evidence already associated with a different transaction')
            data = json.loads(source.normalized_json)
            if (Decimal(data['amount']), data['currency'], data['event_type']) != (tx.amount, tx.currency, tx.event_type):
                raise ValueError('Conflicting evidence cannot be silently merged')
            source.transaction_id = tx.id
            source.status = 'LINKED'
            s.add(AuditLog(action='RECONCILIATION', payload=canonical_json(dict(
                source_id=source.id, transaction_id=tx.id,
                rule='USER_CONFIRMED_MATCH', actor=actor, reason=reason,
                recorded_at=recorded))))

    def post(self, transaction_id, debit_account, credit_account, *, confirmed=False,
             recorded_at=None):
        """One balanced journal per transaction after user verification.

        Account codes use ASSET/LIABILITY/EXPENSE/INCOME/EQUITY:<local id>.
        No imported snapshot is changed. Opening entries require explicit confirmation.
        """
        if not confirmed:
            raise ValueError('User confirmation required')
        expected = {
            'INCOME': ('ASSET', 'INCOME'), 'CASH_EXPENSE': ('EXPENSE', 'ASSET'),
            'CARD_EXPENSE': ('EXPENSE', 'LIABILITY'), 'CARD_REPAYMENT': ('LIABILITY', 'ASSET'),
            'CASH_REFUND': ('ASSET', 'EXPENSE'), 'CARD_REFUND': ('LIABILITY', 'EXPENSE'),
            'TRANSFER': ('ASSET', 'ASSET'), 'FUND_PURCHASE': ('ASSET', 'ASSET'),
            'DIVIDEND': ('ASSET', 'INCOME'), 'INTEREST': ('EXPENSE', 'ASSET'),
            'OPENING_ASSET': ('ASSET', 'EQUITY'), 'OPENING_LIABILITY': ('EQUITY', 'LIABILITY'),
            'EXPENSE': ('EXPENSE', 'ASSET'),
            'INTERNAL_TRANSFER': ('ASSET', 'ASSET'),
            'RECEIVABLE_CREATE': ('ASSET', 'ASSET'),
            'RECEIVABLE_SETTLEMENT': ('ASSET', 'ASSET'),
            'PAYABLE_CREATE': ('EXPENSE', 'LIABILITY'),
            'PAYABLE_SETTLEMENT': ('LIABILITY', 'ASSET'),
            'PROXY_PURCHASE': ('ASSET', 'ASSET'),
            'SPLIT_EXPENSE': ('EXPENSE', 'ASSET'),
            'INVESTMENT_BUY': ('ASSET', 'ASSET'),
            'INVESTMENT_SELL': ('ASSET', 'ASSET'),
            'DEBT_BORROW': ('ASSET', 'LIABILITY'),
            'DEBT_REPAYMENT': ('LIABILITY', 'ASSET'),
            'CREDIT_CARD_PURCHASE': ('EXPENSE', 'LIABILITY'),
            'CREDIT_CARD_REPAYMENT': ('LIABILITY', 'ASSET'),
            'REFUND': ('ASSET', 'EXPENSE'), 'FEE': ('EXPENSE', 'ASSET'),
        }
        with self.db.session() as s:
            _begin_sqlite_immediate_if_needed(s)
            tx = s.get(CanonicalTransaction, transaction_id)
            if not tx:
                raise ValueError('Transaction not found')
            if tx.event_type not in expected:
                raise ValueError('Event type has no approved accounting rule')
            codes = (debit_account, credit_account)
            if any(not isinstance(c, str) or ':' not in c or not c.split(':', 1)[1] for c in codes):
                raise ValueError('Account code required')
            if tuple(c.split(':')[0] for c in codes) != expected[tx.event_type] or debit_account == credit_account:
                raise ValueError('Account types violate accounting rule')
            prior = s.scalar(select(JournalEntry).where(JournalEntry.transaction_id == tx.id))
            if prior:
                lines = s.scalars(select(JournalLine).where(JournalLine.entry_id == prior.id).order_by(JournalLine.id)).all()
                if [line.account_code for line in lines] != list(codes):
                    raise ValueError('Already posted with different accounts')
                return prior.id
            sources = s.scalars(select(TransactionSource).where(TransactionSource.transaction_id == tx.id)).all()
            if not sources or any(r.status != 'LINKED' for r in sources):
                raise ValueError('Unresolved evidence requires review')
            entry = JournalEntry(transaction_id=tx.id,
                                 effective_at=tx.effective_at or tx.occurred_at,
                                 currency=tx.currency, rule_version=RULE_VERSION,
                                 posted_at=recorded_timestamp(
                                     recorded_at if recorded_at is not None else tx.recorded_at))
            s.add(entry); s.flush()
            s.add_all([JournalLine(entry_id=entry.id, account_code=debit_account, debit=tx.amount, credit=Decimal(0)),
                       JournalLine(entry_id=entry.id, account_code=credit_account, debit=Decimal(0), credit=tx.amount)])
            tx.status = 'VERIFIED'
            s.add(AuditLog(action='ACCOUNTING', payload=canonical_json(dict(entry_id=entry.id,
                transaction_id=tx.id, rule_version=RULE_VERSION))))
            return entry.id

    def post_lines(self, transaction_id, lines, *, confirmed=False, recorded_at=None):
        """Post one canonical event with any number of balanced journal lines.

        This is the relation engine's entry point for split purchases and
        receivable/payable movements. Existing two-line callers continue to use
        :meth:`post`; both paths share the same evidence and immutability rules.
        """
        if not confirmed:
            raise ValueError('User confirmation required')
        normalized = []
        total_debit = Decimal(0)
        total_credit = Decimal(0)
        for line in lines:
            if len(line) != 3:
                raise ValueError('Journal line requires account, debit and credit')
            code, debit, credit = line
            if not isinstance(code, str) or ':' not in code or not code.split(':', 1)[1]:
                raise ValueError('Account code required')
            debit = decimal_value(debit, nonnegative=True) or Decimal(0)
            credit = decimal_value(credit, nonnegative=True) or Decimal(0)
            if debit and credit:
                raise ValueError('A journal line cannot debit and credit simultaneously')
            if not debit and not credit:
                continue
            normalized.append((code, debit, credit))
            total_debit += debit
            total_credit += credit
        if not normalized or total_debit <= 0 or total_debit != total_credit:
            raise ValueError('Journal is unbalanced')
        with self.db.session() as s:
            _begin_sqlite_immediate_if_needed(s)
            tx = s.get(CanonicalTransaction, transaction_id)
            if not tx:
                raise ValueError('Transaction not found')
            direction_rules = {
                'INTERNAL_TRANSFER': ({'ASSET'}, {'ASSET'}),
                'RECEIVABLE_CREATE': ({'ASSET'}, {'ASSET'}),
                'RECEIVABLE_SETTLEMENT': ({'ASSET'}, {'ASSET'}),
                'PROXY_PURCHASE': ({'ASSET'}, {'ASSET'}),
                'INVESTMENT_BUY': ({'ASSET'}, {'ASSET'}),
                'INVESTMENT_SELL': ({'ASSET'}, {'ASSET'}),
                'PAYABLE_CREATE': ({'EXPENSE'}, {'LIABILITY'}),
                'PAYABLE_SETTLEMENT': ({'LIABILITY'}, {'ASSET'}),
                'SPLIT_EXPENSE': ({'EXPENSE', 'ASSET'}, {'ASSET'}),
                'DEBT_BORROW': ({'ASSET'}, {'LIABILITY'}),
                'DEBT_REPAYMENT': ({'LIABILITY'}, {'ASSET'}),
                'CREDIT_CARD_PURCHASE': ({'EXPENSE'}, {'LIABILITY'}),
                'CREDIT_CARD_REPAYMENT': ({'LIABILITY'}, {'ASSET'}),
                'REFUND': ({'ASSET', 'LIABILITY'}, {'EXPENSE', 'ASSET'}),
                'INCOME': ({'ASSET'}, {'INCOME'}),
                'EXPENSE': ({'EXPENSE'}, {'ASSET'}),
                'FEE': ({'EXPENSE'}, {'ASSET'}),
                'DIVIDEND': ({'ASSET'}, {'INCOME'}),
                'FIXED_ASSET_PURCHASE': ({'ASSET', 'EXPENSE'}, {'ASSET'}),
                'ASSET_REVALUATION_GAIN': ({'ASSET'}, {'EQUITY'}),
                'ASSET_REVALUATION_LOSS': ({'EQUITY'}, {'ASSET'}),
                'FIXED_ASSET_DISPOSAL_GAIN': ({'ASSET'}, {'ASSET', 'EQUITY'}),
                'FIXED_ASSET_DISPOSAL_LOSS': ({'ASSET', 'EQUITY'}, {'ASSET'}),
                'CORRECTION_RECLASSIFICATION': ({'ASSET'}, {'EXPENSE'}),
                # Receivable reversal: EXPENSE Dr / ASSET Cr.
                # Payable reversal: LIABILITY Dr / EXPENSE Cr.
                'CORRECTION_REVERSAL': ({'EXPENSE', 'LIABILITY'}, {'ASSET', 'EXPENSE'}),
            }.get(tx.event_type)
            if direction_rules:
                debit_allowed, credit_allowed = direction_rules
                debit_kinds = {code.split(':', 1)[0] for code, debit, _ in normalized if debit}
                credit_kinds = {code.split(':', 1)[0] for code, _, credit in normalized if credit}
                if (not debit_kinds or not credit_kinds or
                        not debit_kinds.issubset(debit_allowed) or
                        not credit_kinds.issubset(credit_allowed)):
                    raise ValueError('Account directions violate accounting rule')
            prior = s.scalar(select(JournalEntry).where(JournalEntry.transaction_id == tx.id))
            if prior:
                existing = s.scalars(select(JournalLine).where(JournalLine.entry_id == prior.id).order_by(JournalLine.id)).all()
                if [(r.account_code, r.debit, r.credit) for r in existing] != normalized:
                    raise ValueError('Already posted with different accounts')
                return prior.id
            sources = s.scalars(select(TransactionSource).where(TransactionSource.transaction_id == tx.id)).all()
            if not sources or any(r.status != 'LINKED' for r in sources):
                raise ValueError('Unresolved evidence requires review')
            if total_debit != tx.amount:
                raise ValueError('Journal total must equal transaction amount')
            entry = JournalEntry(transaction_id=tx.id,
                                 effective_at=tx.effective_at or tx.occurred_at,
                                 currency=tx.currency, rule_version=RULE_VERSION,
                                 posted_at=recorded_timestamp(
                                     recorded_at if recorded_at is not None else tx.recorded_at))
            s.add(entry); s.flush()
            s.add_all([JournalLine(entry_id=entry.id, account_code=code, debit=debit, credit=credit)
                       for code, debit, credit in normalized])
            tx.status = 'VERIFIED'
            s.add(AuditLog(action='ACCOUNTING', payload=canonical_json(dict(
                entry_id=entry.id, transaction_id=tx.id, rule_version=RULE_VERSION,
                line_count=len(normalized), relation_posting=True))))
            return entry.id

    def trial_balance(self, scope, currency, as_of, *, known_at=None):
        """Decimal ledger movements through an aware timestamp, isolated by scope/currency."""
        from datetime import timezone
        cutoff = datetime.fromisoformat(as_of)
        if cutoff.tzinfo is None:
            raise ValueError('Aware cutoff required')
        cutoff = cutoff.astimezone(timezone.utc).isoformat()
        knowledge_cutoff = None
        if known_at is not None:
            knowledge_cutoff = datetime.fromisoformat(known_at)
            if knowledge_cutoff.tzinfo is None:
                raise ValueError('Aware knowledge cutoff required')
            knowledge_cutoff = knowledge_cutoff.astimezone(timezone.utc)
        balances = {}
        with self.db.session() as s:
            rows = s.execute(select(JournalLine, JournalEntry.posted_at).join(JournalEntry).join(CanonicalTransaction).where(
                CanonicalTransaction.scope == scope, JournalEntry.currency == currency,
                JournalEntry.effective_at <= cutoff)).all()
            for row, posted_at in rows:
                if knowledge_cutoff is not None and datetime.fromisoformat(posted_at) > knowledge_cutoff:
                    continue
                balances[row.account_code] = balances.get(row.account_code, Decimal(0)) + row.debit - row.credit
        if sum(balances.values(), Decimal(0)) != 0:
            raise ValueError('Journal is unbalanced')
        return balances

    def statement(self, scope, currency, as_of, *, known_at=None):
        """Movement statement; full wealth balance requires verified opening entries."""
        balances = self.trial_balance(scope, currency, as_of, known_at=known_at)
        totals = {key: sum((v for k, v in balances.items() if k.startswith(key+':')), Decimal(0))
                  for key in ('ASSET', 'LIABILITY', 'EXPENSE', 'INCOME', 'EQUITY')}
        return dict(currency=currency, basis='POSTED_MOVEMENTS_ONLY', assets=totals['ASSET'],
            liabilities=-totals['LIABILITY'], consumption=totals['EXPENSE'], income=-totals['INCOME'],
            net_worth_change=totals['ASSET']+totals['LIABILITY'])

    def historical_statement(self, scope, currency, as_of):
        """Backtest view: economic date and knowledge date both stop at as_of.

        Ordinary statement() intentionally restates history using all posted evidence.
        Backtests must use this method so late imports cannot leak into prior decisions.
        """
        return self.statement(scope, currency, as_of, known_at=as_of)
