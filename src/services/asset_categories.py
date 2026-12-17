"""Product-form classification independent of custody platform."""
from decimal import Decimal
from sqlalchemy import select
from src.models.entities import Instrument, Snapshot
from src.services.ledger import current_holdings

CATEGORIES = {
    "现金与存款": ["现金", "活期存款", "定期存款", "大额存单"],
    "基金": ["货币基金", "债券基金", "股票基金", "指数基金", "混合基金", "黄金基金", "商品基金", "QDII基金", "FOF基金", "其他基金"],
    "债券与债权": ["国债", "地方政府债", "金融债", "企业/公司债", "可转债", "其他债券", "其他债权"],
    "股票": ["A股", "港股", "美股", "其他股票"],
    "银行理财": ["现金管理类理财", "固定收益类理财", "混合类理财", "权益类理财"],
    "黄金与贵金属": ["实物黄金", "积存金", "账户黄金", "白银及其他贵金属"],
    "保险": ["储蓄型保险", "年金险", "投资连结险", "其他保险"],
    "房地产与REITs": ["投资性房产", "REITs"],
    "其他投资": ["信托", "私募股权", "其他另类投资", "其他"],
    "未分类": [],
}
PRODUCT_TYPES = [item for group, items in CATEGORIES.items() for item in [group, *items]]
ALIASES = {"存款": "现金与存款", "债券": "债券与债权", "债权": "债券与债权", "黄金": "黄金与贵金属", "基金": "基金"}


def category_of(value):
    if value in ALIASES:
        return ALIASES[value]
    for group, items in CATEGORIES.items():
        if value == group or value in items:
            return group
    return "未分类"


def asset_overview(db, day, accounts):
    """Use verified position evidence, never infer cash from a balance difference."""
    rows = []
    warnings = []
    with db.session() as session:
        for account in accounts:
            holdings, complete = current_holdings(session, account["id"], day)
            cash_in_positions = False
            for holding, captured in holdings.values():
                instrument = session.get(Instrument, holding.instrument_id)
                group = category_of(instrument.type)
                cash_in_positions |= group == "现金与存款"
                rows.append(dict(platform=account["platform"], account=account["name"], name=instrument.name,
                                 category=group, subtype=instrument.type, value=holding.market_value, date=captured))
            cash = session.scalar(select(Snapshot).where(Snapshot.account_id == account["id"],
                Snapshot.verification_status.in_(("VERIFIED", "MANUAL_CONFIRMED")), Snapshot.captured_at <= day,
                Snapshot.cash.is_not(None)).order_by(Snapshot.captured_at.desc(), Snapshot.id.desc()).limit(1))
            if cash and not cash_in_positions:
                rows.append(dict(platform=account["platform"], account=account["name"], name="账户现金余额",
                                 category="现金与存款", subtype="现金", value=cash.cash, date=cash.captured_at))
            if cash and cash_in_positions:
                warnings.append(account["name"] + "含现金/存款持仓，未叠加汇总现金，请核对覆盖范围")
            if not complete:
                warnings.append(account["name"] + "的持仓清单尚未标记完整")
    groups = []
    total = sum((r["value"] for r in rows if r["value"] is not None), Decimal(0))
    for category in CATEGORIES:
        selected = [r for r in rows if r["category"] == category]
        values = [r["value"] for r in selected if r["value"] is not None]
        if selected:
            value = sum(values, Decimal(0)) if values else None
            groups.append(dict(category=category, value=value, count=len(selected),
                missing=len(selected)-len(values), platforms=len({r["platform"] for r in selected}),
                percent=value / total * 100 if total and value is not None else None))
    return dict(rows=rows, groups=groups, total=total if any(r["value"] is not None for r in rows) else None,
                stale=sum(r["date"] != day for r in rows), warnings=warnings)
