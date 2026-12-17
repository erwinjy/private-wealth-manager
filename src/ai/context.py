from datetime import date
from decimal import Decimal

from sqlalchemy import select

from src.models.entities import Account, Instrument, Reconciliation, TransactionEvent
from src.portfolio.financial_math import allocation, contributions, daily_return, risk_metrics, xirr
from src.services.asset_categories import category_of
from src.services.ledger import LedgerService, current_holdings, latest_snapshot


class ContextBuilder:
    """Build an evidence-bounded explanation context from deterministic facts."""

    def __init__(self, db):
        self.db = db

    def build(self, account_id, day, cashflows_complete=False):
        history = LedgerService(self.db).history(account_id)
        with self.db.session() as session:
            account = session.get(Account, account_id)
            actual = latest_snapshot(session, account_id, day)
            estimated = latest_snapshot(session, account_id, day, "ESTIMATED")
            holdings, complete = current_holdings(session, account_id, day)
            rows, dated_pnl, dates = [], [], []
            for instrument_id, (holding, observed) in holdings.items():
                instrument = session.get(Instrument, instrument_id)
                rows.append((instrument.type, holding.market_value))
                dated_pnl.append((instrument.name, holding.daily_pnl if observed == day else None))
                dates.append(observed)
            if actual and actual.cash is not None and not any(
                category_of(kind) == "现金与存款" for kind, _ in rows
            ):
                rows.append(("现金", actual.cash))
            pnl = actual.daily_pnl if actual and actual.captured_at == day else None
            contribution = contributions(dated_pnl, pnl)
            measured = [row for row in contribution if row["daily_pnl"] is not None]
            measured.sort(key=lambda row: Decimal(row["daily_pnl"]), reverse=True)
            transactions = session.scalars(
                select(TransactionEvent)
                .where(
                    TransactionEvent.account_id == account_id,
                    TransactionEvent.confirmed == True,
                    TransactionEvent.occurred_at <= day,
                )
                .order_by(TransactionEvent.occurred_at)
            ).all()
            flow_by_day = {}
            for transaction in transactions:
                if transaction.event_type in {"DEPOSIT", "WITHDRAWAL"}:
                    sign = Decimal(1) if transaction.event_type == "DEPOSIT" else Decimal(-1)
                    flow_by_day[transaction.occurred_at] = (
                        flow_by_day.get(transaction.occurred_at, Decimal(0))
                        + sign * transaction.amount
                    )
            verified = sorted(
                [
                    row
                    for row in history
                    if row.verification_status == "VERIFIED"
                    and row.captured_at <= day
                    and row.total_asset is not None
                ],
                key=lambda row: row.captured_at,
            )
            returns = []
            for previous, current in zip(verified, verified[1:]):
                if (
                    date.fromisoformat(current.captured_at)
                    - date.fromisoformat(previous.captured_at)
                ).days != 1:
                    continue
                if previous.total_asset and current.daily_pnl is not None:
                    rate = current.daily_pnl / previous.total_asset
                else:
                    rate = daily_return(
                        previous.total_asset,
                        current.total_asset,
                        flow_by_day.get(current.captured_at, Decimal(0)),
                    )
                if rate is not None:
                    returns.append((current.captured_at, rate))
            reconciliation = None
            if actual and estimated and actual.captured_at == estimated.captured_at == day:
                reconciliation = session.scalar(
                    select(Reconciliation)
                    .where(
                        Reconciliation.actual_snapshot_id == actual.id,
                        Reconciliation.estimated_snapshot_id == estimated.id,
                    )
                    .order_by(Reconciliation.id.desc())
                )
            flows = []
            if verified:
                first, last = verified[0], verified[-1]
                flows = [(first.captured_at, -first.total_asset)]
                flows += [
                    (flow_day, -value)
                    for flow_day, value in flow_by_day.items()
                    if first.captured_at < flow_day <= last.captured_at
                ]
                flows.append((last.captured_at, last.total_asset))
            return {
                "date": day,
                "account": {
                    "name": account.name,
                    "institution": account.platform,
                    "institution_type": account.institution_type,
                    "currency": account.currency,
                },
                "verified_date": actual.captured_at if actual else None,
                "verified_total_asset": str(actual.total_asset)
                if actual and actual.total_asset is not None
                else None,
                "verified_daily_pnl": str(pnl) if pnl is not None else None,
                "cumulative_pnl": str(actual.cumulative_pnl)
                if actual and actual.cumulative_pnl is not None
                else None,
                "estimated_date": estimated.captured_at if estimated else None,
                "estimated_total_asset": str(estimated.total_asset)
                if estimated and estimated.total_asset is not None
                else None,
                "estimated_daily_pnl": str(estimated.daily_pnl)
                if estimated
                and estimated.captured_at == day
                and estimated.daily_pnl is not None
                else None,
                "reconciliation_difference": str(reconciliation.difference)
                if reconciliation
                else None,
                "reconciliation_status": reconciliation.status if reconciliation else None,
                "reconciliation_explanation": reconciliation.explanation
                if reconciliation
                else "同日真实值与估值齐备后可校准",
                "allocation": allocation(rows),
                "contributors": contribution,
                "top_contributors": [
                    row for row in measured if Decimal(row["daily_pnl"]) > 0
                ][:5],
                "top_detractors": sorted(
                    [row for row in measured if Decimal(row["daily_pnl"]) < 0],
                    key=lambda row: Decimal(row["daily_pnl"]),
                )[:5],
                "risk_metrics": risk_metrics(returns),
                "xirr": xirr(flows, cashflows_complete),
                "data_quality": {
                    "holdings_complete": complete,
                    "holdings_dates": sorted(set(dates)),
                    "stale_holdings": any(observed != day for observed in dates),
                    "account_stale": bool(actual and actual.captured_at != day),
                    "missing_daily_pnl": pnl is None,
                    "cashflows_complete": cashflows_complete,
                    "return_method": "简单自然日收益率；优先核验日收益/前日资产，否则扣除已录入外部现金流（按日末发生）；非TWR",
                    "allocation_scope": "最新已核验持仓及现金；日期可能不同，缺失值未补零",
                    "contribution_coverage": "仅使用所选日期的产品收益，未覆盖部分不进行分摊",
                },
            }
