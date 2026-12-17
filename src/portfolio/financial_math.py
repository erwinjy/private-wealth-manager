"""Deterministic calculations. Currency operations use Decimal; statistics use ratios."""
from datetime import date
from decimal import Decimal
import math
import numpy as np

ZERO = Decimal(0)


def daily_return(previous_asset, current_asset, external_flow=ZERO):
    """End-of-day cashflow convention; explicitly a simple daily return, not TWR."""
    if previous_asset is None or current_asset is None or previous_asset <= 0:
        return None
    return (current_asset - previous_asset - external_flow) / previous_asset


def allocation(positions):
    buckets = {}
    for kind, value in positions:
        if value is not None:
            buckets[kind] = buckets.get(kind, ZERO) + value
    total = sum(buckets.values(), ZERO)
    return {k: {"value": str(v), "weight": str(v / total) if total else None} for k, v in buckets.items()}


def contributions(positions, portfolio_pnl):
    return [{"name": name, "daily_pnl": str(pnl) if pnl is not None else None,
             "contribution": str(pnl / portfolio_pnl) if pnl is not None and portfolio_pnl not in (None, ZERO) else None}
            for name, pnl in positions]


def risk_metrics(observations, risk_free=0.0, annual_days=365):
    """Observations are (ISO day, flow-adjusted daily return). Require consecutive calendar days."""
    base = {"samples": len(observations), "start": observations[0][0] if observations else None,
            "end": observations[-1][0] if observations else None,
            "annualization_days": annual_days, "risk_free_rate": risk_free,
            "max_drawdown": None, "annualized_volatility": None, "sharpe": None}
    if len(observations) < 30:
        return base | {"reason": "至少需要 30 个连续自然日日收益样本"}
    days = [date.fromisoformat(day) for day, _ in observations]
    if any((b-a).days != 1 for a, b in zip(days, days[1:])):
        return base | {"reason": "历史有缺口；不把跨日收益冒充单日收益"}
    values = np.array([float(r) for _, r in observations], dtype=float)
    if not np.isfinite(values).all() or (values < -1).any():
        return base | {"reason": "存在无效收益率"}
    curve = np.concatenate(([1.0], np.cumprod(1 + values)))
    peaks = np.maximum.accumulate(curve)
    drawdown = np.min(curve / peaks - 1)
    sd = float(np.std(values, ddof=1))
    base["max_drawdown"] = float(drawdown)
    base["annualized_volatility"] = sd * math.sqrt(annual_days)
    if len(values) >= 60 and sd > 1e-12:
        base["sharpe"] = (float(np.mean(values)) - risk_free / annual_days) / sd * math.sqrt(annual_days)
    base["reason"] = "自然日收益；无风险利率默认 0；Sharpe 至少 60 个样本"
    return base


def xirr(flows, complete=False):
    """Cash flows in investor convention; refuse incomplete or multi-sign-change cashflows."""
    if not complete:
        return {"value": None, "reason": "现金流完整性尚未确认"}
    combined = {}
    for day, amount in flows:
        d = date.fromisoformat(day)
        combined[d] = combined.get(d, ZERO) + amount
    ordered = [(d, a) for d, a in sorted(combined.items()) if a]
    signs = [a > 0 for _, a in ordered]
    if len(ordered) < 2 or len(set(signs)) < 2 or ordered[0][0] == ordered[-1][0]:
        return {"value": None, "reason": "需跨日期的正负现金流"}
    if sum(a != b for a, b in zip(signs, signs[1:])) > 1:
        return {"value": None, "reason": "现金流多次变号，可能多解；V0.1 不选择任意解"}
    origin = ordered[0][0]
    terms = [(Decimal((d-origin).days) / Decimal(365), a) for d, a in ordered]

    def npv(rate):
        return sum((amount / ((Decimal(1) + rate) ** years) for years, amount in terms), ZERO)

    lo, hi = Decimal("-0.9999"), Decimal("100")
    a, b = npv(lo), npv(hi)
    if a * b > 0:
        return {"value": None, "reason": "求解区间内无唯一可识别根"}
    for _ in range(160):
        mid = (lo + hi) / 2
        c = npv(mid)
        if abs(c) < Decimal("0.00000001"):
            return {"value": str(mid), "reason": "已确认完整现金流"}
        if a * c <= 0:
            hi = mid
        else:
            lo, a = mid, c
    return {"value": str((lo+hi)/2), "reason": "已确认完整现金流"}

