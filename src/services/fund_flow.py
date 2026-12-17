"""Unified fund-flow and relationship ledger.

The payment platform is only a carrier. Every operation below creates one
canonical transaction, posts balanced journal lines through GeneralLedger and
stores an explicit economic relation for reporting, reconciliation and the
future graph view.
"""
from datetime import datetime, timezone
from decimal import Decimal
import json
import uuid
from functools import wraps

from sqlalchemy import func, select

from src.models.entities import (
    Account, AuditLog, CanonicalTransaction, FundFlowRelation, LiabilityAccount,
    Payable, PayableSettlement, Person, Receivable, ReceivableSettlement,
    TransactionGroup, TransactionSplit, TransferMatch, RefundRelation,
)
from src.services.general_ledger import GeneralLedger, canonical_json, recorded_timestamp
from src.services.ledger import decimal_value
from src.services.obligation_reconciliation import (
    CURRENT_STATE_VALIDATION, HISTORICAL_RECONSTRUCTION,
    full_reversal_decision, inspect_obligation,
)


PERSON_KINDS = {"ME", "FAMILY", "FRIEND", "COMPANY", "OTHER"}
RELATION_STATUSES = {"OPEN", "PARTIALLY_SETTLED", "SETTLED", "OVERDUE", "CANCELLED"}


def atomic_write(method):
    """Keep a complete economic event inside one retry-safe database commit."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.db.atomic():
            return method(self, *args, **kwargs)
    return wrapped


def _aware(value):
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(str(value))
    if result.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return result.astimezone(timezone.utc).isoformat()


def _positive(value):
    result = decimal_value(value, nonnegative=True)
    if result is None or result <= 0:
        raise ValueError("金额必须大于零")
    return result


class UnifiedLedger:
    """Single write path for wallet, debt, investment and relationship flows."""

    def __init__(self, db):
        self.db = db
        self.ledger = GeneralLedger(db)

    def create_person(self, display_name, kind="OTHER", *, scope="personal", code=None):
        display_name = str(display_name or "").strip()
        if not display_name:
            raise ValueError("Person 名称不能为空")
        if kind not in PERSON_KINDS:
            raise ValueError("无效的 Person 类型")
        code = (code or display_name).strip()
        with self.db.session() as s:
            if s.scalar(select(Person).where(Person.scope == scope, Person.code == code)):
                raise ValueError("Person code 已存在")
            row = Person(scope=scope, code=code, display_name=display_name, kind=kind)
            s.add(row); s.flush()
            s.add(AuditLog(action="ACCOUNTING", payload=canonical_json({
                "operation": "CREATE_PERSON", "person_id": row.id, "kind": kind})))
            return row.id

    def list_people(self, scope="personal"):
        with self.db.session() as s:
            return [{"id": p.id, "code": p.code, "display_name": p.display_name,
                     "kind": p.kind, "active": p.active}
                    for p in s.scalars(select(Person).where(Person.scope == scope).order_by(Person.id))]

    def add_account(self, name, provider, account_type="现金", *, owner_id=None,
                    currency="CNY", last4=None, alias=None, institution_type="其他", note=""):
        name = str(name or "").strip(); provider = str(provider or "").strip()
        if not name or not provider:
            raise ValueError("账户名称和平台不能为空")
        if currency not in {"CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"}:
            raise ValueError("不支持的币种")
        with self.db.session() as s:
            if owner_id is None:
                owner = s.scalar(select(Person).where(Person.scope == "personal", Person.code == "ME"))
                owner_id = owner.id if owner else None
            elif not s.get(Person, owner_id):
                raise ValueError("Person 不存在")
            row = Account(name=name, platform=provider, account_type=account_type,
                          institution_type=institution_type, currency=currency, note=str(note or "").strip(),
                          owner_id=owner_id, last4=str(last4).strip() if last4 else None,
                          alias=str(alias).strip() if alias else None, active=True)
            s.add(row); s.flush()
            s.add(AuditLog(action="ACCOUNTING", payload=canonical_json({
                "operation": "CREATE_ACCOUNT", "account_id": row.id, "owner_id": owner_id})))
            return row.id

    def _account(self, session, account_id):
        row = session.get(Account, account_id)
        if not row or not row.active:
            raise ValueError("资金账户不存在或已停用")
        return row

    def _person(self, session, person_id):
        row = session.get(Person, person_id)
        if not row or not row.active:
            raise ValueError("Person 不存在或已停用")
        return row

    @staticmethod
    def _require_me_account(session, account, scope="personal"):
        """Require a settlement account owned by the user's ME identity."""
        me = session.scalar(select(Person).where(Person.scope == scope, Person.code == "ME"))
        if not me or account.owner_id != me.id:
            raise ValueError("结算必须使用本人账户")
        return me

    @staticmethod
    def _require_owned_liability(session, liability, owner_id):
        if not liability or liability.owner_id != owner_id:
            raise ValueError("负债账户不属于当前账套的经济所有人")

    @staticmethod
    def _code(kind, value):
        return f"{kind}:{value}"

    def _event(self, scope, event_type, amount, currency, occurred_at, *, merchant="", memo="",
               recorded_at=None):
        message_id = f"unified-{uuid.uuid4().hex}"
        event = {"event_type": event_type, "amount": str(amount), "currency": currency,
                 "occurred_at": _aware(occurred_at), "merchant": merchant or memo}
        return self.ledger.ingest(scope, "UNIFIED_LEDGER", message_id, event,
                                  f"unified:{message_id}", reference_verified=True,
                                  recorded_at=recorded_at)["transaction_id"]

    def _relation(self, transaction_id, relation_type, amount, currency, **fields):
        allowed = {"group_id", "from_account_id", "to_account_id", "person_id", "receivable_id",
                    "payable_id", "liability_id", "confidence", "status", "metadata_json"}
        values = {key: value for key, value in fields.items() if key in allowed}
        values.setdefault("confidence", Decimal("1")); values.setdefault("status", "VERIFIED")
        values.setdefault("metadata_json", "{}")
        with self.db.session() as s:
            row = FundFlowRelation(transaction_id=transaction_id, relation_type=relation_type,
                                   amount=amount, currency=currency, **values)
            s.add(row); s.flush()
            s.add(AuditLog(action="ACCOUNTING", payload=canonical_json({
                "operation": "FUND_FLOW_RELATION", "relation_id": row.id,
                "transaction_id": transaction_id, "relation_type": relation_type})))
            return row.id

    def _group(self, scope, event_type, amount, currency, *, payer_account_id=None,
               counterparty_person_id=None, description="", group_key=None, status="OPEN"):
        with self.db.session() as s:
            row = TransactionGroup(scope=scope, group_key=group_key or f"group-{uuid.uuid4().hex}",
                                   event_type=event_type, original_amount=amount, currency=currency,
                                   payer_account_id=payer_account_id,
                                   counterparty_person_id=counterparty_person_id,
                                   status=status, description=description or "")
            s.add(row); s.flush()
            return row.id

    @atomic_write
    def internal_transfer(self, scope, occurred_at, from_account_id, to_account_id, amount, *, memo=""):
        amount = _positive(amount)
        with self.db.session() as s:
            source = self._account(s, from_account_id); destination = self._account(s, to_account_id)
            if source.id == destination.id:
                raise ValueError("转出和转入账户不能相同")
            if source.currency != destination.currency:
                raise ValueError("跨币种转账需要先记录换汇事件")
            if source.owner_id is None or source.owner_id != destination.owner_id:
                raise ValueError("只有同一 Person 的账户才能记为本人内部转账")
            currency = source.currency
        tx = self._event(scope, "INTERNAL_TRANSFER", amount, currency, occurred_at, memo=memo)
        self.ledger.post_lines(tx, [(self._code("ASSET", f"account:{to_account_id}"), amount, 0),
                                    (self._code("ASSET", f"account:{from_account_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "INTERNAL_TRANSFER", amount, currency,
                       from_account_id=from_account_id, to_account_id=to_account_id)
        with self.db.session() as s:
            s.add(TransferMatch(transaction_id=tx, from_account_id=from_account_id,
                                to_account_id=to_account_id, match_score=Decimal("1"),
                                status="AUTO_MATCHED", rationale="同一 Person 的明确账户关系"))
        return tx

    @atomic_write
    def account_event(self, scope, occurred_at, account_id, event_type, amount, *,
                     instrument_id=None, category="其他", memo=""):
        """Record legacy cash/investment actions through the unified journal."""
        amount = _positive(amount)
        with self.db.session() as s:
            account = self._account(s, account_id)
            currency = account.currency
        event_type = str(event_type).upper()
        if event_type == "DEPOSIT":
            tx = self._event(scope, "INTERNAL_TRANSFER", amount, currency, occurred_at, memo=memo)
            lines = [(self._code("ASSET", f"account:{account_id}"), amount, 0),
                     (self._code("ASSET", f"unresolved-transfer:{account_id}"), 0, amount)]
            relation = "ACCOUNT_TRANSFER_IN"
        elif event_type == "WITHDRAWAL":
            tx = self._event(scope, "INTERNAL_TRANSFER", amount, currency, occurred_at, memo=memo)
            lines = [(self._code("ASSET", f"unresolved-transfer:{account_id}"), amount, 0),
                     (self._code("ASSET", f"account:{account_id}"), 0, amount)]
            relation = "ACCOUNT_TRANSFER_OUT"
        elif event_type == "FEE":
            tx = self._event(scope, "FEE", amount, currency, occurred_at, merchant=category, memo=memo)
            lines = [(self._code("EXPENSE", category or "fee"), amount, 0),
                     (self._code("ASSET", f"account:{account_id}"), 0, amount)]
            relation = "FEE"
        elif event_type == "DIVIDEND":
            tx = self._event(scope, "DIVIDEND", amount, currency, occurred_at, memo=memo)
            lines = [(self._code("ASSET", f"account:{account_id}"), amount, 0),
                     (self._code("INCOME", "dividend"), 0, amount)]
            relation = "DIVIDEND"
        elif event_type in {"BUY", "SELL"}:
            tx = self._event(scope, "INVESTMENT_BUY" if event_type == "BUY" else "INVESTMENT_SELL",
                             amount, currency, occurred_at, memo=memo)
            # Older desktop dialogs only collected the amount and event type.
            # Keep those writes valid while preserving an explicit asset bucket;
            # callers that know the instrument still get the precise instrument
            # key.  The fallback is intentionally marked as unidentified in the
            # metadata of the canonical event rather than inventing a security.
            investment_key = (f"instrument:{instrument_id}" if instrument_id is not None
                              else f"account:{account_id}:unidentified-investment")
            investment = self._code("ASSET", investment_key)
            cash = self._code("ASSET", f"account:{account_id}")
            lines = [(investment, amount, 0), (cash, 0, amount)] if event_type == "BUY" else [(cash, amount, 0), (investment, 0, amount)]
            relation = "INVESTMENT_BUY" if event_type == "BUY" else "INVESTMENT_SELL"
        else:
            raise ValueError("不支持的统一账本事件")
        self.ledger.post_lines(tx, lines, confirmed=True)
        relation_fields = {"from_account_id": account_id}
        if relation.startswith("ACCOUNT_TRANSFER_"):
            relation_fields.update(status="REVIEW_REQUIRED", confidence=Decimal(0),
                                   metadata_json=json.dumps({"counter_account": "UNKNOWN"}))
        self._relation(tx, relation, amount, currency, **relation_fields)
        return tx

    @atomic_write
    def proxy_purchase(self, scope, occurred_at, payer_account_id, person_id, amount, *,
                       category="代买/垫付", description=""):
        amount = _positive(amount)
        with self.db.session() as s:
            account = self._account(s, payer_account_id); person = self._person(s, person_id)
            if account.owner_id is None:
                raise ValueError("付款账户尚未绑定 Person")
            if person.id == account.owner_id:
                raise ValueError("本人不能作为自己的应收对象")
            currency = account.currency
        group = self._group(scope, "PROXY_PURCHASE", amount, currency,
                            payer_account_id=payer_account_id, counterparty_person_id=person_id,
                            description=description)
        with self.db.session() as s:
            receivable = Receivable(group_id=group, person_id=person_id, original_amount=amount,
                                    remaining_amount=amount, currency=currency, status="OPEN",
                                    description=description or category)
            s.add(receivable); s.flush(); receivable_id = receivable.id
        tx = self._event(scope, "PROXY_PURCHASE", amount, currency, occurred_at, merchant=category, memo=description)
        self.ledger.post_lines(tx, [(self._code("ASSET", f"receivable:{receivable_id}"), amount, 0),
                                    (self._code("ASSET", f"account:{payer_account_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "PROXY_PURCHASE", amount, currency, group_id=group,
                       from_account_id=payer_account_id, person_id=person_id, receivable_id=receivable_id)
        return {"transaction_id": tx, "group_id": group, "receivable_id": receivable_id}

    @atomic_write
    def settle_receivable(self, scope, occurred_at, receivable_id, receiving_account_id, amount, *,
                          memo="", recorded_at=None):
        amount = _positive(amount)
        effective_time = _aware(occurred_at)
        knowledge_time = recorded_timestamp(
            recorded_at if recorded_at is not None else effective_time)
        with self.db.session() as s:
            receivable = s.get(Receivable, receivable_id)
            if not receivable or receivable.status in {"SETTLED", "CANCELLED"}:
                raise ValueError("应收款不存在或已结清")
            position = inspect_obligation(
                s, "RECEIVABLE", receivable_id, mode=CURRENT_STATE_VALIDATION)
            if not position.is_reconciled:
                raise ValueError(
                    f"RECONCILIATION_CONTRADICTION:{position.reason_code}")
            account = self._account(s, receiving_account_id)
            group = s.get(TransactionGroup, receivable.group_id)
            payer = self._account(s, group.payer_account_id) if group and group.payer_account_id else None
            if payer:
                if payer.owner_id is None or account.owner_id != payer.owner_id:
                    raise ValueError("回款必须进入原付款人的本人账户")
            if account.currency != receivable.currency or amount > position.remaining_amount:
                raise ValueError("回款金额超过应收余额或币种不一致")
            currency = receivable.currency; group_id = receivable.group_id; person_id = receivable.person_id
        tx = self._event(scope, "RECEIVABLE_SETTLEMENT", amount, currency, effective_time,
                         memo=memo, recorded_at=knowledge_time)
        self.ledger.post_lines(tx, [(self._code("ASSET", f"account:{receiving_account_id}"), amount, 0),
                                    (self._code("ASSET", f"receivable:{receivable_id}"), 0, amount)],
                               confirmed=True, recorded_at=knowledge_time)
        with self.db.session() as s:
            row = s.get(Receivable, receivable_id)
            row.remaining_amount = position.remaining_amount - amount
            row.status = "SETTLED" if row.remaining_amount == 0 else "PARTIALLY_SETTLED"
            s.add(ReceivableSettlement(receivable_id=receivable_id, transaction_id=tx,
                                       account_id=receiving_account_id, amount=amount,
                                       occurred_at=effective_time, effective_at=effective_time,
                                       recorded_at=knowledge_time,
                                       temporal_quality="EXPLICIT_BITEMPORAL"))
        self._relation(tx, "RECEIVABLE_SETTLEMENT", amount, currency, group_id=group_id,
                       to_account_id=receiving_account_id, person_id=person_id,
                       receivable_id=receivable_id)
        return tx

    @atomic_write
    def payable_create(self, scope, occurred_at, beneficiary_person_id, amount, *,
                       category="代付消费", currency="CNY", description="",
                       recorded_at=None):
        amount = _positive(amount)
        effective_time = _aware(occurred_at)
        knowledge_time = recorded_timestamp(
            recorded_at if recorded_at is not None else effective_time)
        with self.db.session() as s:
            self._person(s, beneficiary_person_id)
        group = self._group(scope, "PAYABLE_CREATE", amount, currency,
                            counterparty_person_id=beneficiary_person_id, description=description)
        with self.db.session() as s:
            payable = Payable(group_id=group, person_id=beneficiary_person_id, original_amount=amount,
                              remaining_amount=amount, currency=currency, status="OPEN",
                              description=description or category)
            s.add(payable); s.flush(); payable_id = payable.id
        tx = self._event(scope, "PAYABLE_CREATE", amount, currency, effective_time,
                         merchant=category, memo=description, recorded_at=knowledge_time)
        self.ledger.post_lines(tx, [(self._code("EXPENSE", category), amount, 0),
                                    (self._code("LIABILITY", f"payable:{payable_id}"), 0, amount)],
                               confirmed=True, recorded_at=knowledge_time)
        self._relation(tx, "PAYABLE_CREATE", amount, currency, group_id=group,
                       person_id=beneficiary_person_id, payable_id=payable_id)
        return {"transaction_id": tx, "group_id": group, "payable_id": payable_id}

    @atomic_write
    def settle_payable(self, scope, occurred_at, payable_id, paying_account_id, amount, *,
                       memo="", recorded_at=None):
        amount = _positive(amount)
        effective_time = _aware(occurred_at)
        knowledge_time = recorded_timestamp(
            recorded_at if recorded_at is not None else effective_time)
        with self.db.session() as s:
            payable = s.get(Payable, payable_id)
            if not payable or payable.status in {"SETTLED", "CANCELLED"}:
                raise ValueError("应付款不存在或已结清")
            position = inspect_obligation(
                s, "PAYABLE", payable_id, mode=CURRENT_STATE_VALIDATION)
            if not position.is_reconciled:
                raise ValueError(
                    f"RECONCILIATION_CONTRADICTION:{position.reason_code}")
            account = self._account(s, paying_account_id)
            self._require_me_account(s, account, scope)
            if account.currency != payable.currency or amount > position.remaining_amount:
                raise ValueError("还款金额超过应付余额或币种不一致")
            currency = payable.currency; group_id = payable.group_id; person_id = payable.person_id
        tx = self._event(scope, "PAYABLE_SETTLEMENT", amount, currency, effective_time,
                         memo=memo, recorded_at=knowledge_time)
        self.ledger.post_lines(tx, [(self._code("LIABILITY", f"payable:{payable_id}"), amount, 0),
                                    (self._code("ASSET", f"account:{paying_account_id}"), 0, amount)],
                               confirmed=True, recorded_at=knowledge_time)
        with self.db.session() as s:
            row = s.get(Payable, payable_id)
            row.remaining_amount = position.remaining_amount - amount
            row.status = "SETTLED" if row.remaining_amount == 0 else "PARTIALLY_SETTLED"
            s.add(PayableSettlement(payable_id=payable_id, transaction_id=tx,
                                    account_id=paying_account_id, amount=amount,
                                    occurred_at=effective_time, effective_at=effective_time,
                                    recorded_at=knowledge_time,
                                    temporal_quality="EXPLICIT_BITEMPORAL"))
        self._relation(tx, "PAYABLE_SETTLEMENT", amount, currency, group_id=group_id,
                       from_account_id=paying_account_id, person_id=person_id, payable_id=payable_id)
        return tx

    @atomic_write
    def split_purchase(self, scope, occurred_at, payer_account_id, splits, *, category="消费", description=""):
        if not splits:
            raise ValueError("分摊明细不能为空")
        with self.db.session() as s:
            account = self._account(s, payer_account_id); currency = account.currency
            normalized = []
            total = Decimal(0)
            for item in splits:
                amount = _positive(item.get("amount")); kind = item.get("component_type", "EXPENSE")
                if kind not in {"EXPENSE", "RECEIVABLE"}:
                    raise ValueError("分摊类型必须是 EXPENSE 或 RECEIVABLE")
                person_id = item.get("person_id")
                if kind == "RECEIVABLE": self._person(s, person_id)
                normalized.append((kind, amount, person_id, item.get("category", category)))
                total += amount
        group = self._group(scope, "SPLIT_EXPENSE", total, currency,
                            payer_account_id=payer_account_id, description=description)
        receivables = []
        lines = []; split_rows = []
        for kind, amount, person_id, item_category in normalized:
            if kind == "EXPENSE":
                lines.append((self._code("EXPENSE", item_category), amount, 0))
                split_rows.append((kind, amount, person_id, None, item_category))
            else:
                with self.db.session() as s:
                    row = Receivable(group_id=group, person_id=person_id, original_amount=amount,
                                     remaining_amount=amount, currency=currency, status="OPEN",
                                     description=description or "拼单回款")
                    s.add(row); s.flush(); rid = row.id
                receivables.append(rid)
                lines.append((self._code("ASSET", f"receivable:{rid}"), amount, 0))
                split_rows.append((kind, amount, person_id, rid, item_category))
        lines.append((self._code("ASSET", f"account:{payer_account_id}"), 0, total))
        tx = self._event(scope, "SPLIT_EXPENSE", total, currency, occurred_at, merchant=category, memo=description)
        self.ledger.post_lines(tx, lines, confirmed=True)
        with self.db.session() as s:
            for kind, amount, person_id, rid, item_category in split_rows:
                s.add(TransactionSplit(transaction_id=tx, group_id=group, component_type=kind,
                                       amount=amount, currency=currency, person_id=person_id,
                                       receivable_id=rid, category=item_category))
                if rid is not None:
                    # A split child has its own provenance edge; consumers do
                    # not infer position identity from aggregate metadata.
                    s.add(FundFlowRelation(
                        transaction_id=tx, group_id=group,
                        relation_type="SPLIT_RECEIVABLE_CREATION",
                        from_account_id=payer_account_id, person_id=person_id,
                        receivable_id=rid, amount=amount, currency=currency,
                        confidence=Decimal(1), status="VERIFIED",
                        metadata_json=json.dumps({
                            "parent_event": tx, "creation_relation": True,
                        }, ensure_ascii=False, sort_keys=True)))
        self._relation(tx, "SPLIT_EXPENSE", total, currency, group_id=group,
                       from_account_id=payer_account_id, metadata_json=json.dumps(
                           {"receivables": receivables}, ensure_ascii=False))
        return {"transaction_id": tx, "group_id": group, "receivable_ids": receivables}

    @atomic_write
    def investment_buy(self, scope, occurred_at, cash_account_id, investment_account_id, amount, *, memo=""):
        amount = _positive(amount)
        with self.db.session() as s:
            cash = self._account(s, cash_account_id); investment = self._account(s, investment_account_id)
            if cash.currency != investment.currency: raise ValueError("投资账户币种不一致")
            if cash.owner_id is None or cash.owner_id != investment.owner_id:
                raise ValueError("投资账户必须属于同一 Person")
            currency = cash.currency
        tx = self._event(scope, "INVESTMENT_BUY", amount, currency, occurred_at, memo=memo)
        self.ledger.post_lines(tx, [(self._code("ASSET", f"account:{investment_account_id}"), amount, 0),
                                    (self._code("ASSET", f"account:{cash_account_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "INVESTMENT_BUY", amount, currency,
                       from_account_id=cash_account_id, to_account_id=investment_account_id)
        return tx

    @atomic_write
    def debt_borrow(self, scope, occurred_at, receiving_account_id, liability_id, amount, *, memo=""):
        amount = _positive(amount)
        with self.db.session() as s:
            account = self._account(s, receiving_account_id); liability = s.get(LiabilityAccount, liability_id)
            if not liability or account.currency != liability.currency: raise ValueError("负债账户或币种无效")
            owner = self._require_me_account(s, account, scope)
            self._require_owned_liability(s, liability, owner.id)
            currency = account.currency
        tx = self._event(scope, "DEBT_BORROW", amount, currency, occurred_at, memo=memo)
        self.ledger.post_lines(tx, [(self._code("ASSET", f"account:{receiving_account_id}"), amount, 0),
                                    (self._code("LIABILITY", f"loan:{liability_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "DEBT_BORROW", amount, currency, to_account_id=receiving_account_id,
                       liability_id=liability_id)
        return tx

    @atomic_write
    def debt_repayment(self, scope, occurred_at, liability_id, paying_account_id, amount, *, memo=""):
        amount = _positive(amount)
        with self.db.session() as s:
            liability = s.get(LiabilityAccount, liability_id); account = self._account(s, paying_account_id)
            if not liability or account.currency != liability.currency: raise ValueError("负债或币种无效")
            owner = self._require_me_account(s, account, scope)
            self._require_owned_liability(s, liability, owner.id)
            currency = account.currency
        tx = self._event(scope, "DEBT_REPAYMENT", amount, currency, occurred_at, memo=memo)
        self.ledger.post_lines(tx, [(self._code("LIABILITY", f"loan:{liability_id}"), amount, 0),
                                    (self._code("ASSET", f"account:{paying_account_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "DEBT_REPAYMENT", amount, currency,
                       from_account_id=paying_account_id, liability_id=liability_id)
        return tx

    @atomic_write
    def refund(self, scope, occurred_at, original_transaction_id, receiving_account_id, amount, *,
               category="消费", memo="", recorded_at=None):
        amount = _positive(amount)
        effective_time = _aware(occurred_at)
        knowledge_time = recorded_timestamp(
            recorded_at if recorded_at is not None else effective_time)
        with self.db.session() as s:
            original = s.get(CanonicalTransaction, original_transaction_id)
            account = self._account(s, receiving_account_id)
            owner = self._require_me_account(s, account, scope)
            if not original or original.scope != scope:
                raise ValueError("原交易不存在或不属于当前账套")
            if original.event_type not in {"CASH_EXPENSE", "CARD_EXPENSE", "EXPENSE",
                                           "CREDIT_CARD_PURCHASE", "FEE", "SPLIT_EXPENSE"}:
                raise ValueError("只有费用类交易可以登记退款")
            refund_rows = s.scalars(select(RefundRelation).where(
                RefundRelation.original_transaction_id == original_transaction_id)).all()
            refunded = sum((row.refund_amount for row in refund_rows), Decimal(0))
            if amount + refunded > original.amount or account.currency != original.currency:
                raise ValueError("退款金额超过原交易或币种不一致")
            card_liability = s.scalar(select(FundFlowRelation.liability_id).where(
                FundFlowRelation.transaction_id == original_transaction_id,
                FundFlowRelation.liability_id.is_not(None)))
            if card_liability:
                self._require_owned_liability(s, s.get(LiabilityAccount, card_liability), owner.id)
            splits = s.scalars(select(TransactionSplit).where(
                TransactionSplit.transaction_id == original_transaction_id).order_by(TransactionSplit.id)).all()
            currency = original.currency
        tx = self._event(scope, "REFUND", amount, currency, effective_time,
                         merchant=category, memo=memo, recorded_at=knowledge_time)
        debit = (self._code("LIABILITY", f"card:{card_liability}") if card_liability
                 else self._code("ASSET", f"account:{receiving_account_id}"))
        lines = [(debit, amount, 0)]
        receivable_reversals = []
        if splits:
            # Apply cumulative refunds deterministically across the immutable original
            # split order. This makes repeated partial refunds add up exactly and
            # guarantees a full refund reverses every original component once.
            before = refunded
            after = refunded + amount
            offset = Decimal(0)
            for split in splits:
                before_part = min(max(before - offset, Decimal(0)), split.amount)
                after_part = min(max(after - offset, Decimal(0)), split.amount)
                reversal = after_part - before_part
                offset += split.amount
                if reversal <= 0:
                    continue
                if split.component_type == "EXPENSE":
                    lines.append((self._code("EXPENSE", split.category or category), 0, reversal))
                elif split.component_type == "RECEIVABLE" and split.receivable_id:
                    with self.db.session() as s:
                        receivable = s.get(Receivable, split.receivable_id)
                        if not receivable or receivable.remaining_amount < reversal:
                            raise ValueError("已结算应收的退款归属需要人工复核")
                    lines.append((self._code("ASSET", f"receivable:{split.receivable_id}"), 0, reversal))
                    receivable_reversals.append((split.receivable_id, reversal))
                else:
                    raise ValueError("原交易分摊证据不完整，退款需要人工复核")
        else:
            lines.append((self._code("EXPENSE", category), 0, amount))
        self.ledger.post_lines(tx, lines, confirmed=True, recorded_at=knowledge_time)
        with self.db.session() as s:
            for receivable_id, reversal in receivable_reversals:
                receivable = s.get(Receivable, receivable_id)
                receivable.remaining_amount -= reversal
                receivable.status = "CANCELLED" if receivable.remaining_amount == 0 else "PARTIALLY_SETTLED"
                s.add(ReceivableSettlement(receivable_id=receivable_id,
                    transaction_id=tx, account_id=receiving_account_id,
                    amount=reversal, occurred_at=effective_time,
                    effective_at=effective_time, recorded_at=knowledge_time,
                    temporal_quality="EXPLICIT_BITEMPORAL"))
            s.add(RefundRelation(original_transaction_id=original_transaction_id,
                                 refund_transaction_id=tx, refund_amount=amount))
        self._relation(tx, "REFUND", amount, currency, to_account_id=receiving_account_id,
                       liability_id=card_liability)
        return tx

    @atomic_write
    def credit_card_purchase(self, scope, occurred_at, liability_id, amount, *, category="消费", memo=""):
        amount = _positive(amount)
        with self.db.session() as s:
            liability = s.get(LiabilityAccount, liability_id)
            if not liability: raise ValueError("信用卡负债账户不存在")
            owner = s.scalar(select(Person).where(Person.scope == scope, Person.code == "ME"))
            if not owner:
                raise ValueError("当前账套没有本人身份")
            self._require_owned_liability(s, liability, owner.id)
            currency = liability.currency
        tx = self._event(scope, "CREDIT_CARD_PURCHASE", amount, currency, occurred_at, merchant=category, memo=memo)
        self.ledger.post_lines(tx, [(self._code("EXPENSE", category), amount, 0),
                                    (self._code("LIABILITY", f"card:{liability_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "CREDIT_CARD_PURCHASE", amount, currency, liability_id=liability_id)
        return tx

    @atomic_write
    def credit_card_repayment(self, scope, occurred_at, liability_id, paying_account_id, amount, *, memo=""):
        amount = _positive(amount)
        with self.db.session() as s:
            liability = s.get(LiabilityAccount, liability_id); account = self._account(s, paying_account_id)
            if not liability or liability.currency != account.currency: raise ValueError("信用卡或币种无效")
            owner = self._require_me_account(s, account, scope)
            self._require_owned_liability(s, liability, owner.id)
            currency = account.currency
        tx = self._event(scope, "CREDIT_CARD_REPAYMENT", amount, currency, occurred_at, memo=memo)
        self.ledger.post_lines(tx, [(self._code("LIABILITY", f"card:{liability_id}"), amount, 0),
                                    (self._code("ASSET", f"account:{paying_account_id}"), 0, amount)], confirmed=True)
        self._relation(tx, "CREDIT_CARD_REPAYMENT", amount, currency,
                       from_account_id=paying_account_id, liability_id=liability_id)
        return tx

    @atomic_write
    def post_imported_transaction(self, transaction_id, debit_account, credit_account, *, confirmed=True):
        """Compatibility bridge: legacy imports still enter the same relation ledger."""
        entry_id = self.ledger.post(transaction_id, debit_account, credit_account, confirmed=confirmed)
        with self.db.session() as s:
            tx = s.get(CanonicalTransaction, transaction_id)
            existing = s.scalar(select(FundFlowRelation).where(FundFlowRelation.transaction_id == transaction_id))
            if tx and not existing:
                s.add(FundFlowRelation(transaction_id=transaction_id, relation_type=tx.event_type,
                                       amount=tx.amount, currency=tx.currency, confidence=Decimal("1"),
                                       status="VERIFIED", metadata_json=json.dumps({
                                           "legacy_debit": debit_account,
                                           "legacy_credit": credit_account}, ensure_ascii=False)))
                s.add(AuditLog(action="ACCOUNTING", payload=canonical_json({
                    "operation": "BRIDGE_IMPORTED_TRANSACTION", "transaction_id": transaction_id})))
        return entry_id

    def relations(self, scope, *, relation_type=None):
        with self.db.session() as s:
            q = select(FundFlowRelation, CanonicalTransaction).join(
                CanonicalTransaction, CanonicalTransaction.id == FundFlowRelation.transaction_id
            ).where(CanonicalTransaction.scope == scope)
            if relation_type: q = q.where(FundFlowRelation.relation_type == relation_type)
            return [{"id": rel.id, "transaction_id": rel.transaction_id, "type": rel.relation_type,
                     "amount": rel.amount, "currency": rel.currency, "from_account_id": rel.from_account_id,
                     "to_account_id": rel.to_account_id, "person_id": rel.person_id,
                     "receivable_id": rel.receivable_id, "payable_id": rel.payable_id,
                     "liability_id": rel.liability_id, "confidence": rel.confidence,
                     "status": rel.status} for rel, _ in s.execute(q).all()]

    def outstanding(self, scope, currency="CNY"):
        with self.db.session() as s:
            people = {p.id: p.display_name for p in s.scalars(select(Person))}
            receivables = []
            contradictions = []
            for row in s.scalars(select(Receivable).join(TransactionGroup).where(
                    TransactionGroup.scope == scope, Receivable.currency == currency)):
                position = inspect_obligation(
                    s, "RECEIVABLE", row.id, mode=CURRENT_STATE_VALIDATION)
                remaining = position.remaining_amount
                if not position.is_reconciled:
                    contradictions.append(position.as_dict())
                    receivables.append({"id": row.id, "person": people.get(row.person_id, ""),
                                        "amount": remaining,
                                        "status": "RECONCILIATION_CONTRADICTION"})
                elif remaining > 0:
                    status = position.status
                    receivables.append({"id": row.id, "person": people.get(row.person_id, ""),
                                        "amount": remaining, "status": status})
            payables = []
            for row in s.scalars(select(Payable).join(TransactionGroup).where(
                    TransactionGroup.scope == scope, Payable.currency == currency)):
                position = inspect_obligation(
                    s, "PAYABLE", row.id, mode=CURRENT_STATE_VALIDATION)
                remaining = position.remaining_amount
                if not position.is_reconciled:
                    contradictions.append(position.as_dict())
                    payables.append({"id": row.id, "person": people.get(row.person_id, ""),
                                     "amount": remaining,
                                     "status": "RECONCILIATION_CONTRADICTION"})
                elif remaining > 0:
                    status = position.status
                    payables.append({"id": row.id, "person": people.get(row.person_id, ""),
                                     "amount": remaining, "status": status})
            return {"receivables": receivables, "payables": payables,
                    "receivable_total": sum((r["amount"] for r in receivables), Decimal(0)),
                    "payable_total": sum((r["amount"] for r in payables), Decimal(0)),
                    "status": "REVIEW_REQUIRED" if contradictions else "VERIFIED",
                    "reconciliation_contradictions": contradictions}

    def obligation_reconciliation(self, position_type, position_id, *,
                                  mode=CURRENT_STATE_VALIDATION,
                                  economic_as_of=None, knowledge_as_of=None):
        """Expose conservation using an explicit reconciliation mode.

        The public default is the documented current-state validation view for
        backward compatibility. Historical callers must pass
        ``mode=HISTORICAL_RECONSTRUCTION``; cutoff presence never switches the
        reconciliation mode.
        """
        if mode not in {CURRENT_STATE_VALIDATION, HISTORICAL_RECONSTRUCTION}:
            raise ValueError("invalid obligation reconciliation mode")
        with self.db.session() as s:
            return inspect_obligation(
                s, position_type, position_id, mode=mode,
                economic_cutoff=_aware(economic_as_of) if economic_as_of else None,
                knowledge_cutoff=_aware(knowledge_as_of) if knowledge_as_of else None,
            ).as_dict()

    def reversal_safety(self, position_type, position_id):
        """Read-only fail-closed decision shared by receivable/payable paths."""
        with self.db.session() as s:
            return full_reversal_decision(s, position_type, position_id)
