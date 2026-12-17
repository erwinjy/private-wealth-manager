"""Independent liability ledger. Outstanding balances are positive amounts owed."""
from decimal import Decimal
from datetime import date
import calendar
from sqlalchemy import select
from src.models.entities import Account, LiabilityAccount, LiabilitySnapshot, LiabilityPayment, AuditLog, Person, Snapshot
from src.services.ledger import decimal_value, valid_day
import json

LIABILITY_TYPES = ["信用卡", "住房贷款", "车辆贷款", "消费贷款", "经营贷款", "教育贷款", "亲友借款", "其他负债"]
CURRENCIES = {"CNY", "USD", "HKD", "EUR", "JPY", "GBP", "AUD", "CAD", "SGD"}


def latest_liability_snapshot(session, liability_id, day=None):
    query = select(LiabilitySnapshot).where(LiabilitySnapshot.liability_id == liability_id)
    if day:
        query = query.where(LiabilitySnapshot.captured_at <= day)
    return session.scalar(query.order_by(LiabilitySnapshot.captured_at.desc(), LiabilitySnapshot.id.desc()).limit(1))


class LiabilityService:
    def __init__(self, db): self.db = db

    def add(self, platform, name, type, currency="CNY", credit_limit=None, annual_rate=None, due_day=None, note="", statement_day=None,
            *, scope="personal", owner_id=None):
        if not platform.strip() or not name.strip(): raise ValueError("请填写银行 / 平台和负债名称")
        if type not in LIABILITY_TYPES: raise ValueError("请选择有效的负债类型")
        if currency not in CURRENCIES: raise ValueError("请选择支持的币种")
        limit = decimal_value(credit_limit, nonnegative=True)
        rate = decimal_value(annual_rate, nonnegative=True)
        if rate is not None and rate > 100: raise ValueError("年利率不能超过 100%")
        if due_day not in (None, "") and not 1 <= int(due_day) <= 31: raise ValueError("还款日请输入 1 至 31")
        if statement_day not in (None, "") and not 1 <= int(statement_day) <= 31: raise ValueError("账单日请输入 1 至 31")
        with self.db.session() as s:
            if owner_id is None:
                owner = s.scalar(select(Person).where(Person.scope == scope, Person.code == "ME"))
                owner_id = owner.id if owner else None
            elif not s.get(Person, owner_id):
                raise ValueError("负债所有人不存在")
            row = LiabilityAccount(owner_id=owner_id, platform=platform.strip(), name=name.strip(), type=type, currency=currency,
                credit_limit=limit, annual_rate=rate, due_day=int(due_day) if due_day not in (None, "") else None, note=note.strip())
            row.statement_day=int(statement_day) if statement_day not in (None, "") else None
            s.add(row); s.flush()
            s.add(AuditLog(action="CREATE_LIABILITY", payload=json.dumps({"liability_id": row.id}, ensure_ascii=False)))
            return row.id

    def record_balance(self, liability_id, day, balance, minimum_payment=None, source="manual"):
        day = valid_day(day); balance = decimal_value(balance, nonnegative=True)
        minimum = decimal_value(minimum_payment, nonnegative=True)
        if balance is None: raise ValueError("请填写当前未还余额")
        if minimum is not None and minimum > balance: raise ValueError("最低还款额不能超过未还余额")
        with self.db.session() as s:
            account = s.get(LiabilityAccount, liability_id)
            if not account: raise ValueError("负债账户不存在")
            row = LiabilitySnapshot(liability_id=liability_id, captured_at=day, balance=balance,
                                    minimum_payment=minimum, source=source)
            s.add(row); s.flush()
            s.add(AuditLog(action="RECORD_LIABILITY_BALANCE", payload=json.dumps({"liability_id": liability_id,
                "snapshot_id": row.id, "date": day, "balance": str(balance)}, ensure_ascii=False)))
            return row.id

    def repay(self, liability_id, day, amount):
        """Legacy balance projection for callers without a funding account.

        New UI and integrations must call :meth:`repay_from_account`, which
        records the cash-to-liability movement in UnifiedLedger first. Keeping
        this projection method preserves old imports without guessing which
        bank or wallet actually paid the bill.
        """
        day = valid_day(day); amount = decimal_value(amount, nonnegative=True)
        if amount is None or amount <= 0: raise ValueError("还款金额必须大于零")
        with self.db.session() as s:
            account = s.get(LiabilityAccount, liability_id)
            if not account: raise ValueError("负债账户不存在")
            latest = latest_liability_snapshot(s, liability_id, day)
            if not latest: raise ValueError("请先记录未还余额")
            if amount > latest.balance: raise ValueError("还款金额不能超过当前未还余额")
            payment = LiabilityPayment(liability_id=liability_id, occurred_at=day, amount=amount)
            s.add(payment)
            snapshot = LiabilitySnapshot(liability_id=liability_id, captured_at=day,
                balance=latest.balance-amount, source="repayment")
            s.add(snapshot); s.flush()
            s.add(AuditLog(action="REPAY_LIABILITY", payload=json.dumps({"liability_id": liability_id,
                "payment_id": payment.id, "amount": str(amount), "balance": str(snapshot.balance)}, ensure_ascii=False)))

    def repay_from_account(self, liability_id, day, amount, paying_account_id, *, scope="personal"):
        """Repay through UnifiedLedger so the cash movement and debt movement
        are one balanced economic event. The snapshot/payment projection is kept
        for the existing liability overview and remains derived from that event.
        """
        from src.services.fund_flow import UnifiedLedger
        amount = decimal_value(amount, nonnegative=True)
        if amount is None or amount <= 0:
            raise ValueError("还款金额必须大于零")
        with self.db.atomic():
            with self.db.session() as s:
                account = s.get(LiabilityAccount, liability_id)
                funding = s.get(Account, paying_account_id)
                owner = s.get(Person, funding.owner_id) if funding else None
                if not account or not funding or not owner or owner.scope != scope or account.owner_id != owner.id:
                    raise ValueError("负债与付款账户不属于当前账套的同一经济所有人")
                kind = account.type
                latest = latest_liability_snapshot(s, liability_id, day)
                if not latest:
                    raise ValueError("请先记录未还余额")
                if amount > latest.balance:
                    raise ValueError("还款金额不能超过当前未还余额")
            engine = UnifiedLedger(self.db)
            tx = (engine.credit_card_repayment if kind == "信用卡" else engine.debt_repayment)(
                scope, day + "T12:00:00+00:00", liability_id, paying_account_id, amount)
            self.repay(liability_id, day, amount)
            with self.db.session() as s:
                asset = s.scalar(select(Snapshot).where(
                    Snapshot.account_id == paying_account_id,
                    Snapshot.verification_status == "VERIFIED",
                    Snapshot.captured_at <= day).order_by(Snapshot.captured_at.desc(), Snapshot.id.desc()))
                if asset and asset.total_asset is not None:
                    if asset.total_asset < amount or (asset.cash is not None and asset.cash < amount):
                        raise ValueError("核验现金余额不足，不能生成还款后的资产快照")
                    s.add(Snapshot(account_id=paying_account_id, captured_at=day,
                        source="LEDGER_REPAYMENT", verification_status="VERIFIED",
                        total_asset=asset.total_asset - amount,
                        cash=asset.cash - amount if asset.cash is not None else None,
                        daily_pnl=asset.daily_pnl, cumulative_pnl=asset.cumulative_pnl,
                        holdings_complete=asset.holdings_complete))
            return tx

    def overview(self, day, currency="CNY", type="全部负债", *, scope="personal"):
        with self.db.session() as s:
            accounts = s.scalars(select(LiabilityAccount).join(Person).where(
                                 LiabilityAccount.currency == currency, Person.scope == scope)
                                 .order_by(LiabilityAccount.platform, LiabilityAccount.id)).all()
            if type != "全部负债": accounts = [a for a in accounts if a.type == type]
            rows=[]
            for a in accounts:
                snap = latest_liability_snapshot(s, a.id, day)
                due_date=None
                if a.due_day:
                    current=date.fromisoformat(day);year,month=current.year,current.month
                    candidate=date(year,month,min(a.due_day,calendar.monthrange(year,month)[1]))
                    if candidate<current:
                        absolute=year*12+month;year,zero_month=divmod(absolute,12);month=zero_month+1
                        candidate=date(year,month,min(a.due_day,calendar.monthrange(year,month)[1]))
                    due_date=candidate.isoformat()
                utilization=(snap.balance/a.credit_limit if snap and a.credit_limit and a.credit_limit>0 else None)
                rows.append(dict(id=a.id, platform=a.platform, name=a.name, type=a.type, currency=a.currency,
                    balance=snap.balance if snap else None, date=snap.captured_at if snap else None,
                    minimum=snap.minimum_payment if snap else None, limit=a.credit_limit, rate=a.annual_rate,
                    due_day=a.due_day,statement_day=a.statement_day,due_date=due_date,utilization=utilization,
                    future_due=snap.balance if snap else None,stale=bool(snap and snap.captured_at != day)))
            known=[r for r in rows if r["balance"] is not None]
            total=sum((r["balance"] for r in known), Decimal(0)) if known or not rows else None
            cards=sum((r["balance"] for r in known if r["type"] == "信用卡"), Decimal(0))
            loans=sum((r["balance"] for r in known if r["type"] != "信用卡"), Decimal(0))
            return dict(rows=rows,total=total,cards=cards,loans=loans,known=len(known),accounts=len(rows),
                        stale=sum(r["stale"] for r in rows))
