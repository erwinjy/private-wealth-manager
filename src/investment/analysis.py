"""Decimal-exact S11 investment calculations over explicit source evidence.

These are analytical projections. No function writes CanonicalTransaction,
JournalEntry, or Financial Truth, and absent cost-basis/flow evidence stays
unknown rather than being inferred from a balance difference.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Iterable, Mapping

from src.portfolio.financial_math import xirr


ZERO = Decimal("0")
ONE = Decimal("1")
VERIFIED = frozenset({"VERIFIED", "VERIFIED_STATEMENT"})


def money(value: object, name: str) -> Decimal:
    if isinstance(value, (float, bool)) or value is None:
        raise ValueError(f"{name} requires a finite Decimal or decimal string")
    try:
        result = Decimal(value)
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError(f"{name} requires a finite Decimal or decimal string") from exc
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result


def instant(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("timezone-aware timestamp required") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return parsed.astimezone(timezone.utc)


def period_returns(periods: Iterable[Mapping[str, object]], *,
                   economic_as_of: str, knowledge_as_of: str | None = None) -> dict:
    """Calculate TWR only from contiguous dated valuations and explicit flows."""
    economic = instant(economic_as_of)
    knowledge = instant(knowledge_as_of) if knowledge_as_of else None
    rows = list(periods)
    if not rows:
        return {"status": "INSUFFICIENT_EVIDENCE", "twr": None,
                "mwr": None, "periods": [], "reason": "NO_PERIOD_EVIDENCE"}
    factor = ONE
    details = []
    flows: list[tuple[str, Decimal]] = []
    previous_end: datetime | None = None
    previous_close: Decimal | None = None
    quality = "VERIFIED"
    for row in rows:
        start = instant(str(row["start_at"]))
        end = instant(str(row["end_at"]))
        recorded = instant(str(row["recorded_at"]))
        if start >= end or end > economic or (knowledge and recorded > knowledge):
            raise ValueError("period violates economic/knowledge cutoff")
        if previous_end is not None and previous_end != start:
            return {"status": "PARTIAL", "twr": None, "mwr": None,
                    "periods": details, "reason": "PERIOD_GAP_OR_OVERLAP"}
        previous_end = end
        opening = money(row["opening_value"], "opening_value")
        closing = money(row["closing_value"], "closing_value")
        external_flow = money(row["external_flow"], "external_flow")
        if previous_close is not None and opening != previous_close:
            return {"status": "REVIEW_REQUIRED", "twr": None, "mwr": None,
                    "periods": details, "reason": "VALUATION_BOUNDARY_MISMATCH"}
        previous_close = closing
        # This formula supports end-boundary cashflows only. An earlier flow
        # needs a valuation at its own boundary, not an invented timing rule.
        flow_at = row.get("external_flow_at", row["end_at"])
        if external_flow and instant(str(flow_at)) != end:
            return {"status": "INSUFFICIENT_EVIDENCE", "twr": None, "mwr": None,
                    "periods": details, "reason": "FLOW_BOUNDARY_VALUATION_REQUIRED"}
        if opening <= ZERO or closing < ZERO:
            raise ValueError("invalid portfolio valuation")
        if not str(row.get("source_id") or "").strip():
            raise ValueError("source_id is required")
        evidence_quality = str(row.get("quality") or "UNKNOWN")
        if evidence_quality not in VERIFIED:
            if evidence_quality != "ESTIMATED":
                quality = "PARTIAL"
            elif quality == "VERIFIED":
                quality = "ESTIMATED"
        period_return = (closing - opening - external_flow) / opening
        if period_return < -ONE:
            raise ValueError("period return below -100% contradicts valuations")
        factor *= ONE + period_return
        details.append({"start_at": start.isoformat(), "end_at": end.isoformat(),
                        "return": str(period_return), "source_id": row["source_id"],
                        "quality": evidence_quality})
        if not flows:
            flows.append((start.date().isoformat(), -opening))
        if external_flow:
            flows.append((end.date().isoformat(), -external_flow))
    flows.append((previous_end.date().isoformat(), money(rows[-1]["closing_value"],
                                                           "closing_value")))
    mwr_result = xirr(flows, complete=True)
    return {"status": quality, "twr": str(factor - ONE),
            "mwr": mwr_result["value"],
            "mwr_reason": mwr_result["reason"], "periods": details,
            "reason": None if quality == "VERIFIED" else "SOURCE_QUALITY_NOT_VERIFIED"}


def pnl(*, proceeds: object | None = None, cost_basis: object | None = None,
        market_value: object | None = None, source_ids: Iterable[str] = (),
        quality: str = "UNKNOWN") -> dict:
    """Distinguish realized and unrealized P/L; never assume a missing basis."""
    refs = tuple(str(source).strip() for source in source_ids)
    if any(not ref for ref in refs):
        raise ValueError("blank source identity")
    basis = money(cost_basis, "cost_basis") if cost_basis is not None else None
    realized = (money(proceeds, "proceeds") - basis
                if proceeds is not None and basis is not None and len(set(refs)) >= 2 else None)
    unrealized = (money(market_value, "market_value") - basis
                  if market_value is not None and basis is not None and len(set(refs)) >= 2 else None)
    result_status = (quality if quality in VERIFIED else "REVIEW_REQUIRED")
    if basis is None or (realized is None and unrealized is None):
        result_status = "INSUFFICIENT_EVIDENCE"
    return {"realized": str(realized) if realized is not None else None,
            "unrealized": str(unrealized) if unrealized is not None else None,
            "status": result_status, "source_ids": list(refs),
            "tax_liability": None, "accounting_authority": False}


def fixed_income_sensitivity(*, market_value: object, modified_duration: object,
                             yield_change: object, source_ids: Iterable[str]) -> dict:
    refs = tuple(str(source).strip() for source in source_ids)
    if len(set(refs)) < 2 or any(not ref for ref in refs):
        raise ValueError("valuation and duration/yield source identities required")
    value = money(market_value, "market_value")
    duration = money(modified_duration, "modified_duration")
    delta = money(yield_change, "yield_change")
    if value < ZERO or duration < ZERO or abs(delta) > ONE:
        raise ValueError("invalid fixed-income sensitivity input")
    return {"first_order_price_change": str(-value * duration * delta),
            "status": "ESTIMATED", "method": "FIRST_ORDER_DURATION_ONLY",
            "source_ids": list(refs), "accounting_authority": False}


def benchmark_difference(*, portfolio_return: object, benchmark_start: object,
                         benchmark_end: object, source_ids: Iterable[str],
                         source_quality: str) -> dict:
    refs = tuple(str(source).strip() for source in source_ids)
    if len(refs) < 2 or any(not ref for ref in refs):
        raise ValueError("two benchmark source identities required")
    start = money(benchmark_start, "benchmark_start")
    end = money(benchmark_end, "benchmark_end")
    if start <= ZERO or end < ZERO:
        raise ValueError("invalid benchmark level")
    benchmark = (end - start) / start
    active = money(portfolio_return, "portfolio_return") - benchmark
    return {"benchmark_return": str(benchmark), "active_return": str(active),
            "status": source_quality if source_quality in VERIFIED else "PARTIAL",
            "source_ids": list(refs), "accounting_authority": False}
