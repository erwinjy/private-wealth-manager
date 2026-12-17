from decimal import Decimal
from datetime import date, timedelta
from sqlalchemy import select
from src.models.entities import Snapshot, PositionSnapshot, Instrument, Account, Reconciliation, AuditLog, TransactionEvent
from src.services.ledger import current_holdings, latest_snapshot, LedgerService, valid_day
from src.portfolio.reconciliation import reconcile
import json


def estimate(db, account_id, day, provider):
    day = valid_day(day)
    settings = LedgerService(db).settings()
    with db.session() as s:
        account = s.get(Account, account_id)
        actual = latest_snapshot(s, account_id, day)
        if actual is None:
            raise ValueError("请先建立真实账本")
        holdings, complete = current_holdings(s, account_id, day)
        if not complete:
            raise ValueError("请先确认一份完整持仓清单，避免部分持仓被当成总资产")
        if actual.cash is None:
            raise ValueError("请确认现金余额（没有现金请填写 0）")
        values, missing = [], []
        for instrument_id, (holding, observed) in holdings.items():
            instrument = s.get(Instrument, instrument_id)
            quote = provider.quote(instrument.code, day) if instrument.code else None
            if quote and (quote.date != day or quote.code != instrument.code or
                          not isinstance(quote.price, Decimal) or not quote.price.is_finite() or quote.price <= 0):
                raise ValueError("行情提供者返回了无效价格或错误日期")
            if holding.quantity is None or quote is None or quote.currency != account.currency:
                missing.append(instrument.name)
            else:
                values.append((instrument_id, holding.quantity, holding.quantity * quote.price))
        if missing:
            raise ValueError("缺少份额、当日净值或币种不匹配：" + "、".join(missing))
        total = sum((value for _, _, value in values), actual.cash)
        prior_day = (date.fromisoformat(day)-timedelta(days=1)).isoformat()
        previous = latest_snapshot(s, account_id, prior_day)
        if not previous or previous.captured_at != prior_day or previous.total_asset is None:
            previous = latest_snapshot(s, account_id, prior_day, "ESTIMATED")
        daily_pnl = None
        if previous and previous.captured_at == prior_day and previous.total_asset is not None:
            events = s.scalars(select(TransactionEvent).where(TransactionEvent.account_id == account_id,
                TransactionEvent.confirmed == True, TransactionEvent.occurred_at == day)).all()
            flow = sum((e.amount if e.event_type == "DEPOSIT" else -e.amount for e in events
                        if e.event_type in {"DEPOSIT", "WITHDRAWAL"}), Decimal(0))
            daily_pnl = total - previous.total_asset - flow
        snap = Snapshot(account_id=account_id, captured_at=day, source=provider.name,
                        verification_status="ESTIMATED", total_asset=total, cash=actual.cash,
                        holdings_complete=True, daily_pnl=daily_pnl)
        s.add(snap)
        s.flush()
        for instrument_id, quantity, value in values:
            s.add(PositionSnapshot(snapshot_id=snap.id, instrument_id=instrument_id,
                                   market_value=value, quantity=quantity, confidence="1"))
        if actual.captured_at == day and actual.total_asset is not None:
            r = reconcile(actual.total_asset, total, Decimal(settings["normal_threshold"]),
                          Decimal(settings["warning_threshold"]), Decimal(settings["amount_threshold"]))
            s.add(Reconciliation(account_id=account_id, date=day, actual_snapshot_id=actual.id,
                  estimated_snapshot_id=snap.id, actual_value=actual.total_asset, estimated_value=total,
                  difference=r.difference, difference_pct=r.difference_pct, status=r.status, explanation=r.explanation))
        s.add(AuditLog(action="ESTIMATE", payload=json.dumps({"snapshot_id": snap.id,
            "holdings_dates": [day for _, day in holdings.values()], "cash_date": actual.captured_at,
            "provider": provider.name})))
        return snap.id
