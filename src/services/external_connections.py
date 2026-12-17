"""Provider connection diagnostics and durable market-data ingestion."""
from datetime import date
from sqlalchemy import select

from src.models.entities import Account, Instrument, MarketQuote, Position
from src.services.valuation_v1 import MarketEvidenceStore


def test_email_connection(provider, source_center=None):
    """Return metadata only; never expose message content in diagnostics."""
    result = provider.collect(None)
    if source_center is not None:
        source_center.record_result(getattr(provider, 'name', 'IMAP_EMAIL'), result)
    return {
        "status": result.status,
        "messages": len(result.facts),
        "reason": result.reason,
    }


def fetch_market_data(db, provider, symbol, day, source_center=None):
    requested_symbol = (symbol or "").strip().upper()
    if not requested_symbol or len(requested_symbol) > 32:
        raise ValueError("请输入有效的证券或基金代码")
    normalized_day = date.fromisoformat(day).isoformat()
    if normalized_day > date.today().isoformat():
        raise ValueError("不能下载未来日期的行情")
    result = provider.fetch(requested_symbol, normalized_day)
    if source_center is not None:
        source_center.record_result(getattr(provider, 'name', provider.__class__.__name__), result)
    stored = []
    statuses = set()
    store = MarketEvidenceStore(db)
    for fact in result.facts:
        stored.append(store.add(fact))
        statuses.add(fact.verification_status)
        # Compatibility bridge for the existing account estimate screen. The
        # immutable MarketEvidence record remains the source of truth.
        aliases = {requested_symbol, fact.symbol}
        with db.session() as session:
            for code in aliases:
                quote = session.scalar(select(MarketQuote).where(
                    MarketQuote.code == code,
                    MarketQuote.date == normalized_day,
                    MarketQuote.provider == fact.source,
                ))
                if quote:
                    if quote.price != fact.price or quote.currency != fact.currency:
                        raise ValueError("同一 Provider 的已缓存行情发生冲突，请人工复核")
                else:
                    session.add(MarketQuote(
                        code=code,
                        date=normalized_day,
                        price=fact.price,
                        currency=fact.currency,
                        provider=fact.source,
                    ))
    return {
        "status": result.status,
        "requested_symbol": requested_symbol,
        "symbols": sorted({fact.symbol for fact in result.facts}),
        "facts": len(stored),
        "evidence_statuses": sorted(statuses),
        "reason": result.reason,
    }


def sync_position_market_data(db, day, provider_factory):
    """Fetch quotes for coded, quantified positions without changing holdings."""
    with db.session() as session:
        rows = session.execute(
            select(Instrument.code, Instrument.type, Account.currency)
            .join(Position, Position.instrument_id == Instrument.id)
            .join(Account, Account.id == Position.account_id)
            .where(Instrument.code.is_not(None), Position.quantity.is_not(None))
        ).all()
    requests = {}
    for code, instrument_type, currency in rows:
        clean = (code or "").strip().upper()
        if clean:
            kind = "NAV" if "基金" in (instrument_type or "") else "EOD"
            requests[(clean, kind)] = currency
    if not requests:
        return {
            "status": "REVIEW_REQUIRED",
            "requested": 0,
            "facts": 0,
            "failures": [],
            "reason": "持仓缺少证券代码或确认份额",
        }
    reports = []
    failures = []
    for symbol, kind in sorted(requests):
        report = fetch_market_data(db, provider_factory(kind), symbol, day)
        reports.append(report)
        if not report["facts"]:
            failures.append({"symbol": symbol, "kind": kind, "status": report["status"]})
    facts = sum(report["facts"] for report in reports)
    status = "CONNECTED" if facts and not failures else "PARTIAL" if facts else "DISCONNECTED"
    return {
        "status": status,
        "requested": len(requests),
        "facts": facts,
        "failures": failures,
        "reason": "" if not failures else "部分代码无数据、权限不足或当日未发布",
    }
