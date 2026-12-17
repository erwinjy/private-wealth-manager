"""Money is serialized as decimal TEXT, never SQLite floating point."""
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import Text, ForeignKey, UniqueConstraint, Boolean, Numeric
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


def now():
    return datetime.now(timezone.utc).isoformat()


class DecimalText(TypeDecorator):
    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        # SQLite keeps the frozen schema-14 TEXT representation. PostgreSQL
        # uses an exact NUMERIC type without changing the Python Decimal
        # contract or permitting binary-float binds.
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(38, 12, asdecimal=True))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, float):
            raise ValueError("资金不能以 float 存储")
        d = Decimal(value)
        if not d.is_finite():
            raise ValueError("金额必须是有限数字")
        return str(d)

    def process_result_value(self, value, dialect):
        return Decimal(value) if value is not None else None


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(default="蚂蚁财富")
    institution_type: Mapped[str] = mapped_column(default="待分类")
    account_type: Mapped[str] = mapped_column(default="投资账户")
    note: Mapped[str] = mapped_column(default="")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"), nullable=True)
    last4: Mapped[str | None] = mapped_column(nullable=True)
    alias: Mapped[str | None] = mapped_column(nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    name: Mapped[str]
    currency: Mapped[str] = mapped_column(default="CNY")
    created_at: Mapped[str] = mapped_column(default=now)


class Instrument(Base):
    __tablename__ = "instruments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    code: Mapped[str | None]
    type: Mapped[str] = mapped_column(default="未分类")
    platform_product_id: Mapped[str | None]
    portfolio_id: Mapped[str | None]
    main_product_id: Mapped[str | None]


class Position(Base):
    __tablename__ = "positions"
    __table_args__ = (UniqueConstraint("account_id", "instrument_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    quantity: Mapped[Decimal | None] = mapped_column(DecimalText)
    cost_basis: Mapped[Decimal | None] = mapped_column(DecimalText)
    updated_at: Mapped[str] = mapped_column(default=now)


class Snapshot(Base):
    __tablename__ = "snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    captured_at: Mapped[str] = mapped_column(index=True)
    created_at: Mapped[str] = mapped_column(default=now)
    source: Mapped[str]
    verification_status: Mapped[str]
    total_asset: Mapped[Decimal | None] = mapped_column(DecimalText)
    daily_pnl: Mapped[Decimal | None] = mapped_column(DecimalText)
    cumulative_pnl: Mapped[Decimal | None] = mapped_column(DecimalText)
    cash: Mapped[Decimal | None] = mapped_column(DecimalText)
    holdings_complete: Mapped[bool] = mapped_column(Boolean, default=False)


class PositionSnapshot(Base):
    __tablename__ = "position_snapshots"
    __table_args__ = (UniqueConstraint("snapshot_id", "instrument_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshots.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    market_value: Mapped[Decimal | None] = mapped_column(DecimalText)
    quantity: Mapped[Decimal | None] = mapped_column(DecimalText)
    daily_pnl: Mapped[Decimal | None] = mapped_column(DecimalText)
    holding_pnl: Mapped[Decimal | None] = mapped_column(DecimalText)
    return_pct: Mapped[Decimal | None] = mapped_column(DecimalText)
    confidence: Mapped[str] = mapped_column(default="1")


class ImportRecord(Base):
    __tablename__ = "import_records"
    __table_args__ = (UniqueConstraint("account_id", "source_path_or_hash"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    source_type: Mapped[str]
    source_path_or_hash: Mapped[str]
    parsed_at: Mapped[str] = mapped_column(default=now)
    status: Mapped[str] = mapped_column(default="PENDING")
    raw_json: Mapped[str] = mapped_column(Text)


class Reconciliation(Base):
    __tablename__ = "reconciliations"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    date: Mapped[str]
    actual_snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshots.id"))
    estimated_snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshots.id"))
    actual_value: Mapped[Decimal] = mapped_column(DecimalText)
    estimated_value: Mapped[Decimal] = mapped_column(DecimalText)
    difference: Mapped[Decimal] = mapped_column(DecimalText)
    difference_pct: Mapped[Decimal] = mapped_column(DecimalText)
    status: Mapped[str]
    explanation: Mapped[str]


class TransactionEvent(Base):
    __tablename__ = "transaction_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    event_type: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    quantity: Mapped[Decimal | None] = mapped_column(DecimalText)
    occurred_at: Mapped[str]
    source: Mapped[str]
    confidence: Mapped[str] = mapped_column(default="1")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[str] = mapped_column(default=now)
    action: Mapped[str]
    payload: Mapped[str] = mapped_column(Text)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class MarketQuote(Base):
    __tablename__ = "market_quotes"
    __table_args__ = (UniqueConstraint("code", "date", "provider"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str]
    date: Mapped[str]
    price: Mapped[Decimal] = mapped_column(DecimalText)
    provider: Mapped[str]
    currency: Mapped[str] = mapped_column(default="CNY")


class LiabilityAccount(Base):
    __tablename__ = "liability_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id"), nullable=True)
    platform: Mapped[str]
    name: Mapped[str]
    type: Mapped[str] = mapped_column(default="其他负债")
    currency: Mapped[str] = mapped_column(default="CNY")
    credit_limit: Mapped[Decimal | None] = mapped_column(DecimalText)
    annual_rate: Mapped[Decimal | None] = mapped_column(DecimalText)
    due_day: Mapped[int | None]
    statement_day: Mapped[int | None]
    note: Mapped[str] = mapped_column(default="")
    created_at: Mapped[str] = mapped_column(default=now)


class LiabilitySnapshot(Base):
    __tablename__ = "liability_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    liability_id: Mapped[int] = mapped_column(ForeignKey("liability_accounts.id"), index=True)
    captured_at: Mapped[str] = mapped_column(index=True)
    balance: Mapped[Decimal] = mapped_column(DecimalText)
    minimum_payment: Mapped[Decimal | None] = mapped_column(DecimalText)
    source: Mapped[str] = mapped_column(default="manual")
    created_at: Mapped[str] = mapped_column(default=now)


class LiabilityPayment(Base):
    __tablename__ = "liability_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    liability_id: Mapped[int] = mapped_column(ForeignKey("liability_accounts.id"), index=True)
    occurred_at: Mapped[str] = mapped_column(index=True)
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    source: Mapped[str] = mapped_column(default="manual")
    created_at: Mapped[str] = mapped_column(default=now)


class CanonicalTransaction(Base):
    """One economic event; source messages never independently affect balances."""
    __tablename__ = 'canonical_transactions'
    __table_args__ = (UniqueConstraint('scope', 'identity'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    identity: Mapped[str]
    event_type: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    # ``occurred_at`` is retained as the RC4 compatibility name. From schema
    # 14 onward ``effective_at`` is the authoritative economic time while
    # ``recorded_at`` is the knowledge/recording time.
    occurred_at: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str] = mapped_column(default=now)
    temporal_quality: Mapped[str] = mapped_column(default='EXPLICIT_BITEMPORAL')
    merchant: Mapped[str]
    status: Mapped[str] = mapped_column(default='PENDING')
    created_at: Mapped[str] = mapped_column(default=now)


class TransactionSource(Base):
    __tablename__ = 'transaction_sources'
    __table_args__ = (UniqueConstraint('scope', 'provider', 'message_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    provider: Mapped[str]
    message_id: Mapped[str]
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey('canonical_transactions.id'))
    payload_hash: Mapped[str]
    normalized_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str]
    received_at: Mapped[str] = mapped_column(default=now)


class StatementSourceEvidence(Base):
    """Immutable identity and parser decision for one local statement file."""
    __tablename__ = 'statement_source_evidence'
    __table_args__ = (UniqueConstraint('scope', 'source_file_sha256'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal', index=True)
    source_id: Mapped[str]
    original_filename: Mapped[str]
    provider: Mapped[str]
    source_type: Mapped[str]
    account_alias: Mapped[str]
    source_file_sha256: Mapped[str] = mapped_column(index=True)
    adapter: Mapped[str]
    adapter_version: Mapped[str]
    page_count: Mapped[int]
    parsing_confidence: Mapped[Decimal] = mapped_column(DecimalText)
    status: Mapped[str]
    ingestion_timestamp: Mapped[str] = mapped_column(default=now)


class RawEventEvidence(Base):
    """Immutable source record retained before normalization/classification."""
    __tablename__ = 'raw_event_evidence'
    __table_args__ = (UniqueConstraint('source_evidence_id', 'record_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source_evidence_id: Mapped[int] = mapped_column(
        ForeignKey('statement_source_evidence.id'), index=True)
    source_id: Mapped[str]
    source_file_sha256: Mapped[str] = mapped_column(index=True)
    record_key: Mapped[str]
    source_locator: Mapped[str] = mapped_column(Text)
    raw_text_hash: Mapped[str]
    original_source_text: Mapped[str] = mapped_column(Text)
    original_source_nature: Mapped[str]
    transaction_datetime: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    account_alias: Mapped[str]
    source_transaction_type: Mapped[str]
    confidence: Mapped[Decimal] = mapped_column(DecimalText)
    canonical_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey('canonical_transactions.id'), nullable=True, index=True)
    status: Mapped[str]
    ingestion_timestamp: Mapped[str] = mapped_column(default=now)


class BalanceAnchor(Base):
    """Point-in-time balance evidence; never carried across dates implicitly."""
    __tablename__ = 'balance_anchors'
    __table_args__ = (UniqueConstraint(
        'scope', 'account_id', 'as_of', 'anchor_type', 'source_hash'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal', index=True)
    account_id: Mapped[str] = mapped_column(index=True)
    as_of: Mapped[str] = mapped_column(index=True)
    anchor_type: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    source: Mapped[str]
    source_hash: Mapped[str]
    quality: Mapped[str]
    confidence: Mapped[Decimal] = mapped_column(DecimalText)
    locator: Mapped[str] = mapped_column(Text)
    point_in_time_only: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[str] = mapped_column(default=now)


class SourceReconciliationBridge(Base):
    """Evidence-only bridge between independently dated source balances."""
    __tablename__ = 'source_reconciliation_bridges'
    __table_args__ = (UniqueConstraint('scope', 'bridge_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal', index=True)
    bridge_key: Mapped[str]
    account_id: Mapped[str]
    manual_value: Mapped[Decimal] = mapped_column(DecimalText)
    manual_as_of: Mapped[str]
    manual_source_hash: Mapped[str]
    official_value: Mapped[Decimal] = mapped_column(DecimalText)
    official_as_of: Mapped[str]
    official_source_hash: Mapped[str]
    difference: Mapped[Decimal] = mapped_column(DecimalText)
    intervening_event_ids: Mapped[str] = mapped_column(Text)
    source_authority: Mapped[str]
    status: Mapped[str]
    explanation: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(default=now)


class JournalEntry(Base):
    __tablename__ = 'journal_entries'
    __table_args__ = (UniqueConstraint('transaction_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'))
    effective_at: Mapped[str]
    currency: Mapped[str]
    rule_version: Mapped[str]
    posted_at: Mapped[str] = mapped_column(default=now)


class JournalLine(Base):
    __tablename__ = 'journal_lines'
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey('journal_entries.id'))
    account_code: Mapped[str]
    debit: Mapped[Decimal] = mapped_column(DecimalText)
    credit: Mapped[Decimal] = mapped_column(DecimalText)


class CoreRevision(Base):
    __tablename__ = 'core_revisions'
    id: Mapped[int] = mapped_column(primary_key=True)
    component: Mapped[str]
    version: Mapped[str]
    payload: Mapped[str] = mapped_column(Text)
    digest: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class DecisionRecord(Base):
    __tablename__ = 'decision_records'
    id: Mapped[int] = mapped_column(primary_key=True)
    as_of: Mapped[str]
    payload: Mapped[str] = mapped_column(Text)
    digest: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class DecisionEvent(Base):
    __tablename__ = 'decision_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    decision_id: Mapped[int] = mapped_column(ForeignKey('decision_records.id'))
    kind: Mapped[str]
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(default=now)


class MerchantRule(Base):
    __tablename__ = 'merchant_rules'
    __table_args__ = (UniqueConstraint('scope', 'merchant_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    merchant_key: Mapped[str]
    category: Mapped[str]
    confidence: Mapped[Decimal] = mapped_column(DecimalText)
    confirmed_count: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[str] = mapped_column(default=now)
    updated_at: Mapped[str] = mapped_column(default=now)


class SyncQueueItem(Base):
    __tablename__ = 'sync_queue_items'
    __table_args__ = (UniqueConstraint('device_id', 'client_event_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str]
    client_event_id: Mapped[str]
    payload: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str]
    status: Mapped[str] = mapped_column(default='PENDING')
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str] = mapped_column(default='')
    received_at: Mapped[str] = mapped_column(default=now)
    processed_at: Mapped[str | None]


class MarketEvidence(Base):
    __tablename__ = 'market_evidence'
    __table_args__ = (UniqueConstraint('symbol', 'source', 'observed_at', 'kind'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str]
    price: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    source: Mapped[str]
    observed_at: Mapped[str]
    published_at: Mapped[str]
    retrieved_at: Mapped[str]
    verification_status: Mapped[str]
    kind: Mapped[str]
    digest: Mapped[str]


class PortfolioValuation(Base):
    __tablename__ = 'portfolio_valuations'
    __table_args__ = (UniqueConstraint('scope', 'as_of', 'currency', 'method_version'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    as_of: Mapped[str]
    currency: Mapped[str]
    total: Mapped[Decimal | None] = mapped_column(DecimalText)
    status: Mapped[str]
    components_json: Mapped[str] = mapped_column(Text)
    method_version: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class Person(Base):
    """Economic counterparty identity, independent from a payment platform."""
    __tablename__ = 'persons'
    __table_args__ = (UniqueConstraint('scope', 'code'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal')
    code: Mapped[str]
    display_name: Mapped[str]
    kind: Mapped[str] = mapped_column(default='OTHER')
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[str] = mapped_column(default=now)


class TransactionGroup(Base):
    """A real economic event composed of one or more imported transactions."""
    __tablename__ = 'transaction_groups'
    __table_args__ = (UniqueConstraint('scope', 'group_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    group_key: Mapped[str]
    event_type: Mapped[str]
    original_amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    payer_account_id: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    counterparty_person_id: Mapped[int | None] = mapped_column(ForeignKey('persons.id'), nullable=True)
    status: Mapped[str] = mapped_column(default='OPEN')
    description: Mapped[str] = mapped_column(default='')
    created_at: Mapped[str] = mapped_column(default=now)


class Receivable(Base):
    __tablename__ = 'receivables'
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey('transaction_groups.id'))
    person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    original_amount: Mapped[Decimal] = mapped_column(DecimalText)
    remaining_amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    status: Mapped[str] = mapped_column(default='OPEN')
    created_at: Mapped[str] = mapped_column(default=now)
    due_at: Mapped[str | None] = mapped_column(nullable=True)
    description: Mapped[str] = mapped_column(default='')


class ReceivableSettlement(Base):
    __tablename__ = 'receivable_settlements'
    id: Mapped[int] = mapped_column(primary_key=True)
    receivable_id: Mapped[int] = mapped_column(ForeignKey('receivables.id'), index=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'))
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    # Legacy compatibility alias for economic time.
    occurred_at: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str] = mapped_column(default=now)
    temporal_quality: Mapped[str] = mapped_column(default='EXPLICIT_BITEMPORAL')
    created_at: Mapped[str] = mapped_column(default=now)


class Payable(Base):
    __tablename__ = 'payables'
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey('transaction_groups.id'))
    person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    original_amount: Mapped[Decimal] = mapped_column(DecimalText)
    remaining_amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    status: Mapped[str] = mapped_column(default='OPEN')
    created_at: Mapped[str] = mapped_column(default=now)
    due_at: Mapped[str | None] = mapped_column(nullable=True)
    description: Mapped[str] = mapped_column(default='')


class PayableSettlement(Base):
    __tablename__ = 'payable_settlements'
    id: Mapped[int] = mapped_column(primary_key=True)
    payable_id: Mapped[int] = mapped_column(ForeignKey('payables.id'), index=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'))
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    # Legacy compatibility alias for economic time.
    occurred_at: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str] = mapped_column(default=now)
    temporal_quality: Mapped[str] = mapped_column(default='EXPLICIT_BITEMPORAL')
    created_at: Mapped[str] = mapped_column(default=now)


class TransactionSplit(Base):
    __tablename__ = 'transaction_splits'
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey('transaction_groups.id'), index=True)
    component_type: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    person_id: Mapped[int | None] = mapped_column(ForeignKey('persons.id'), nullable=True)
    receivable_id: Mapped[int | None] = mapped_column(ForeignKey('receivables.id'), nullable=True)
    category: Mapped[str | None] = mapped_column(nullable=True)


class TransferMatch(Base):
    __tablename__ = 'transfer_matches'
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'))
    from_account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    to_account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    match_score: Mapped[Decimal] = mapped_column(DecimalText)
    status: Mapped[str] = mapped_column(default='REVIEW_REQUIRED')
    rationale: Mapped[str] = mapped_column(default='')
    created_at: Mapped[str] = mapped_column(default=now)


class RefundRelation(Base):
    __tablename__ = 'refund_relations'
    id: Mapped[int] = mapped_column(primary_key=True)
    original_transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'))
    refund_transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'))
    refund_amount: Mapped[Decimal] = mapped_column(DecimalText)
    created_at: Mapped[str] = mapped_column(default=now)


class FundFlowRelation(Base):
    """Economic relationship used by every consumer, debt and investment flow."""
    __tablename__ = 'fund_flow_relations'
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey('canonical_transactions.id'), index=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey('transaction_groups.id'), nullable=True)
    relation_type: Mapped[str]
    from_account_id: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey('persons.id'), nullable=True)
    receivable_id: Mapped[int | None] = mapped_column(ForeignKey('receivables.id'), nullable=True)
    payable_id: Mapped[int | None] = mapped_column(ForeignKey('payables.id'), nullable=True)
    liability_id: Mapped[int | None] = mapped_column(ForeignKey('liability_accounts.id'), nullable=True)
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    confidence: Mapped[Decimal] = mapped_column(DecimalText, default=Decimal('1'))
    status: Mapped[str] = mapped_column(default='VERIFIED')
    metadata_json: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[str] = mapped_column(default=now)


class DataSourceState(Base):
    """Non-secret operational state for one configured data source."""
    __tablename__ = 'data_source_states'
    name: Mapped[str] = mapped_column(primary_key=True)
    connection_status: Mapped[str] = mapped_column(default='DISCONNECTED')
    data_status: Mapped[str] = mapped_column(default='UNKNOWN')
    source_quality: Mapped[str] = mapped_column(default='UNKNOWN')
    data_observed_at: Mapped[str | None] = mapped_column(nullable=True)
    last_sync_at: Mapped[str | None] = mapped_column(nullable=True)
    last_success_at: Mapped[str | None] = mapped_column(nullable=True)
    last_error: Mapped[str] = mapped_column(default='')
    coverage_json: Mapped[str] = mapped_column(Text, default='[]')
    config_entry: Mapped[str] = mapped_column(default='')
    updated_at: Mapped[str] = mapped_column(default=now)


class InstrumentIdentityEvidence(Base):
    """Append-only code evidence. The original Instrument.name is never replaced."""
    __tablename__ = 'instrument_identity_evidence'
    __table_args__ = (UniqueConstraint('instrument_id', 'code', 'source', 'available_at'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey('instruments.id'), index=True)
    code: Mapped[str]
    symbol_type: Mapped[str] = mapped_column(default='UNKNOWN')
    source: Mapped[str]
    available_at: Mapped[str]
    valid_until: Mapped[str]
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    payload_digest: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class InstrumentIdentityResolution(Base):
    """Append-only user/provider decision over conflicting identity evidence."""
    __tablename__ = 'instrument_identity_resolutions'
    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey('instruments.id'), index=True)
    code: Mapped[str]
    source: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class TruthSuspense(Base):
    """An unexplained difference; never synthesized into income or spending."""
    __tablename__ = 'truth_suspense'
    __table_args__ = (UniqueConstraint('scope', 'identity'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    identity: Mapped[str]
    currency: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    reason: Mapped[str]
    status: Mapped[str] = mapped_column(default='REVIEW_REQUIRED')
    source: Mapped[str]
    as_of: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class FixedAsset(Base):
    """A non-financial household asset; never part of the IPS denominator."""
    __tablename__ = 'fixed_assets'
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey('persons.id'), index=True)
    asset_type: Mapped[str]
    asset_subtype: Mapped[str] = mapped_column(default='')
    name: Mapped[str]
    brand: Mapped[str] = mapped_column(default='')
    model: Mapped[str] = mapped_column(default='')
    purchase_date: Mapped[str | None] = mapped_column(nullable=True)
    purchase_cost: Mapped[Decimal | None] = mapped_column(DecimalText)
    currency: Mapped[str] = mapped_column(default='CNY')
    profile_json: Mapped[str] = mapped_column(Text, default='{}')
    status: Mapped[str] = mapped_column(default='ACTIVE')
    created_at: Mapped[str] = mapped_column(default=now)


class FixedAssetValuation(Base):
    """Append-only valuation evidence for a fixed/non-financial asset."""
    __tablename__ = 'fixed_asset_valuations'
    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey('fixed_assets.id'), index=True)
    market_value: Mapped[Decimal] = mapped_column(DecimalText)
    market_value_low: Mapped[Decimal | None] = mapped_column(DecimalText)
    market_value_high: Mapped[Decimal | None] = mapped_column(DecimalText)
    liquidation_value: Mapped[Decimal | None] = mapped_column(DecimalText)
    quick_sale_value: Mapped[Decimal | None] = mapped_column(DecimalText)
    valuation_status: Mapped[str]
    confidence_grade: Mapped[str] = mapped_column(default='D')
    source_count: Mapped[int] = mapped_column(default=0)
    valuation_sources: Mapped[str] = mapped_column(Text, default='[]')
    valuation_as_of: Mapped[str] = mapped_column(index=True)
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_override_reason: Mapped[str] = mapped_column(default='')
    created_at: Mapped[str] = mapped_column(default=now)


class PortfolioSnapshotEvidence(Base):
    """Append-only user supplied whole-portfolio evidence.

    Account totals and explicit holdings may be user-confirmed while look-through
    classification remains an estimate.  The original JSON stays local and is
    never bundled into a release archive.
    """
    __tablename__ = 'portfolio_snapshot_evidence'
    __table_args__ = (UniqueConstraint('scope', 'snapshot_date', 'payload_digest'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal', index=True)
    snapshot_date: Mapped[str] = mapped_column(index=True)
    currency: Mapped[str] = mapped_column(default='CNY')
    portfolio_total: Mapped[Decimal] = mapped_column(DecimalText)
    source_type: Mapped[str]
    totals_status: Mapped[str] = mapped_column(default='USER_CONFIRMED')
    classification_status: Mapped[str] = mapped_column(default='ESTIMATED')
    confidence: Mapped[str] = mapped_column(default='MEDIUM')
    payload_digest: Mapped[str]
    payload_json: Mapped[str] = mapped_column(Text)
    source_schema_version: Mapped[str] = mapped_column(default='1.0')
    source_file_sha256: Mapped[str] = mapped_column(default='')
    source_reference: Mapped[str] = mapped_column(default='')
    original_payload_json: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[str] = mapped_column(default=now)


class PortfolioSnapshotImportEvent(Base):
    """Append-only import/rollback state for a portfolio evidence record."""
    __tablename__ = 'portfolio_snapshot_import_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    evidence_id: Mapped[int] = mapped_column(
        ForeignKey('portfolio_snapshot_evidence.id'), index=True)
    action: Mapped[str]
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(default=now)


class CorrectionProposal(Base):
    """Immutable AI/user proposal. Current state is derived from events."""
    __tablename__ = 'correction_proposals'
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal', index=True)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey('canonical_transactions.id'), nullable=True, index=True)
    proposal_type: Mapped[str]
    payload_json: Mapped[str] = mapped_column(Text)
    impact_json: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[str] = mapped_column(Text, default='{}')
    model_name: Mapped[str] = mapped_column(default='DETERMINISTIC_LOCAL')
    created_at: Mapped[str] = mapped_column(default=now)


class CorrectionEvent(Base):
    """Append-only state transition and audit timeline for a proposal."""
    __tablename__ = 'correction_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey('correction_proposals.id'), index=True)
    state: Mapped[str]
    action: Mapped[str]
    actor: Mapped[str] = mapped_column(default='SYSTEM')
    payload_json: Mapped[str] = mapped_column(Text, default='{}')
    effective_at: Mapped[str | None] = mapped_column(nullable=True)
    recorded_at: Mapped[str]
    temporal_quality: Mapped[str] = mapped_column(default='EXPLICIT_BITEMPORAL')
    created_at: Mapped[str] = mapped_column(default=now)


class CorrectionMemory(Base):
    """Feedback choice; automatic rules are candidates until separately enabled."""
    __tablename__ = 'correction_memory'
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(default='personal', index=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey('correction_proposals.id'))
    mode: Mapped[str]
    status: Mapped[str] = mapped_column(default='ONE_TIME')
    rule_json: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[str] = mapped_column(default=now)


class HouseholdRelationshipEvidence(Base):
    """Append-only scope-bound declaration; never changes economic ownership."""
    __tablename__ = 'household_relationship_evidence'
    __table_args__ = (UniqueConstraint('scope', 'relation_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    relation_key: Mapped[str]
    person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    related_person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    relation_type: Mapped[str]
    beneficiary: Mapped[bool] = mapped_column(Boolean, default=False)
    source_reference: Mapped[str]
    evidence_quality: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class PlanningGoalEvidence(Base):
    """A declared goal, not a financial asset or posted transaction."""
    __tablename__ = 'planning_goal_evidence'
    __table_args__ = (UniqueConstraint('scope', 'goal_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    goal_key: Mapped[str]
    title: Mapped[str]
    goal_type: Mapped[str]
    person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    target_amount: Mapped[Decimal] = mapped_column(DecimalText)
    target_date: Mapped[str]
    currency: Mapped[str] = mapped_column(default='CNY')
    source_reference: Mapped[str]
    evidence_quality: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class BudgetAssumptionEvidence(Base):
    """User-declared forward cash-flow assumption; never ledger truth."""
    __tablename__ = 'budget_assumption_evidence'
    __table_args__ = (UniqueConstraint('scope', 'budget_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    budget_key: Mapped[str]
    person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    category: Mapped[str]
    flow_kind: Mapped[str]
    monthly_amount: Mapped[Decimal] = mapped_column(DecimalText)
    start_month: Mapped[str]
    end_month: Mapped[str]
    currency: Mapped[str] = mapped_column(default='CNY')
    source_reference: Mapped[str]
    evidence_quality: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class InsurancePolicyEvidence(Base):
    """Append-only policy inventory; quality is evidence status, not coverage truth."""
    __tablename__ = 'insurance_policy_evidence'
    __table_args__ = (UniqueConstraint('scope', 'policy_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    policy_key: Mapped[str]
    insured_person_id: Mapped[int] = mapped_column(ForeignKey('persons.id'))
    beneficiary_person_id: Mapped[int | None] = mapped_column(
        ForeignKey('persons.id'), nullable=True)
    protection_type: Mapped[str]
    provider: Mapped[str]
    coverage_amount: Mapped[Decimal] = mapped_column(DecimalText)
    annual_premium: Mapped[Decimal | None] = mapped_column(DecimalText, nullable=True)
    currency: Mapped[str] = mapped_column(default='CNY')
    coverage_start: Mapped[str]
    coverage_end: Mapped[str | None] = mapped_column(nullable=True)
    source_reference: Mapped[str]
    evidence_quality: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class AttentionAction(Base):
    """Append-only acknowledgement of a deterministic attention item."""
    __tablename__ = 'attention_actions'
    __table_args__ = (UniqueConstraint('scope', 'idempotency_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    item_key: Mapped[str]
    action: Mapped[str]
    actor: Mapped[str]
    reason: Mapped[str]
    evidence_reference: Mapped[str]
    effective_at: Mapped[str]
    recorded_at: Mapped[str]
    idempotency_key: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class RDAccountMapping(Base):
    """Immutable link from one confirmed pseudonymous source alias to a core account."""
    __tablename__ = 'rd_account_mappings'
    __table_args__ = (UniqueConstraint('scope', 'source_alias_hash'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    source_alias_hash: Mapped[str]
    account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'), index=True)
    decision_sha256: Mapped[str]
    source_reference: Mapped[str]
    recorded_at: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class RDSourceCandidate(Base):
    """Append-only interpretation of an existing RawEventEvidence, never a ledger."""
    __tablename__ = 'rd_source_candidates'
    __table_args__ = (UniqueConstraint('scope', 'raw_event_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    raw_event_id: Mapped[int] = mapped_column(ForeignKey('raw_event_evidence.id'), index=True)
    source_account_id: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    source_system: Mapped[str]
    source_row_fingerprint: Mapped[str]
    hashed_external_id: Mapped[str]
    event_time: Mapped[str]
    date_precision: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(DecimalText)
    currency: Mapped[str]
    source_direction: Mapped[str]
    normalized_json: Mapped[str] = mapped_column(Text)
    extraction_confidence: Mapped[Decimal] = mapped_column(DecimalText)
    review_required: Mapped[bool] = mapped_column(Boolean)
    reconciliation_state: Mapped[str]
    economic_classification: Mapped[str]
    provenance_json: Mapped[str] = mapped_column(Text)
    recorded_at: Mapped[str]
    knowledge_as_of: Mapped[str]
    import_run_id: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)


class RDSourceTimeZoneConfirmation(Base):
    """Append-only user knowledge about the clock used by a sanitized source.

    This never changes the original event text or the earlier candidate.
    """
    __tablename__ = 'rd_source_timezone_confirmations'
    __table_args__ = (UniqueConstraint('scope', 'source_file_sha256', 'confirmation_sha256'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    source_file_sha256: Mapped[str]
    confirmation_sha256: Mapped[str]
    timezone_name: Mapped[str]
    applicable_source_systems: Mapped[str] = mapped_column(Text)
    local_event_count: Mapped[int]
    actor: Mapped[str]
    evidence_reference: Mapped[str]
    recorded_at: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)
