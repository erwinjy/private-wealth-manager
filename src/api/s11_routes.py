"""Thin S11 read routes; analysis never posts a financial fact."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Query, Request

from src.api.errors import not_found, validation
from src.api.s11_schemas import (
    S11BenchmarkRequest, S11BenchmarkResponse, S11CapabilitiesResponse,
    S11CorporateActionsResponse, S11DecisionResponse, S11FixedIncomeRequest,
    S11FixedIncomeResponse, S11HouseholdReportResponse, S11LifecycleResponse,
    S11PortfolioResponse, S11PositionsResponse, S11TaxFactsRequest,
    S11TaxFactsResponse,
    S11PeriodReviewRequest, S11PeriodReviewResponse, S11ReviewedReturnsResponse,
    S11TransitionResponse, S11DecisionEventRequest, S11DecisionEventResponse,
    S11LotReviewRequest,
)
from src.api.serialization import serialize


router = APIRouter(prefix="/s11", tags=["S11 investment analysis"])


def _invoke(request: Request, method: str, *, evidence_service=False, **kwargs):
    try:
        service = request.app.state.s11_evidence if evidence_service else request.app.state.s11_service
        result = getattr(service, method)(**kwargs)
        return {"data": serialize(result)}
    except LookupError as exc:
        raise not_found(str(exc)) from exc
    except ValueError as exc:
        raise validation(str(exc)) from exc


@router.get("/capabilities", response_model=S11CapabilitiesResponse)
def capabilities():
    path = Path(__file__).resolve().parents[2] / "S11_CAPABILITY_MANIFEST.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("candidate") != "PrivateWealthManager-1.0-RC27":
        raise RuntimeError("S11 capability manifest identity mismatch")
    return {"data": payload}


@router.get("/performance/portfolio", response_model=S11PortfolioResponse)
def portfolio(request: Request, economic_as_of: str = Query(...),
              knowledge_as_of: str | None = None, scope: str = "personal",
              limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "portfolio_returns", scope=scope,
                   economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
                   limit=limit, cursor=cursor)


@router.get("/performance/positions", response_model=S11PositionsResponse)
def positions(request: Request, economic_as_of: str = Query(...),
              knowledge_as_of: str | None = None, scope: str = "personal",
              limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "positions", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.get("/investment/lifecycle", response_model=S11LifecycleResponse)
def lifecycle(request: Request, economic_as_of: str = Query(...),
              knowledge_as_of: str | None = None, scope: str = "personal",
              limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "lifecycle", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.get("/investment/corporate-actions", response_model=S11CorporateActionsResponse)
def corporate_actions(request: Request, symbol: str = Query(...),
                      economic_as_of: str = Query(...), knowledge_as_of: str | None = None,
                      limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "corporate_actions", symbol=symbol,
                   economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
                   limit=limit, cursor=cursor)


@router.get("/reports/household", response_model=S11HouseholdReportResponse)
def household_report(request: Request, economic_as_of: str = Query(...),
                     knowledge_as_of: str | None = None, scope: str = "personal"):
    return _invoke(request, "household_report", scope=scope,
                   economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)


@router.get("/decisions/{decision_id}", response_model=S11DecisionResponse)
def decision(request: Request, decision_id: int, scope: str = "personal",
             economic_as_of: str | None = None, knowledge_as_of: str | None = None,
             limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "decision", scope=scope, decision_id=decision_id,
                   economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
                   limit=limit, cursor=cursor)


@router.post("/analysis/fixed-income-risk", response_model=S11FixedIncomeResponse)
def fixed_income_risk(request: Request, body: S11FixedIncomeRequest):
    return _invoke(request, "fixed_income_analysis", **body.model_dump())


@router.get("/investment/fixed-income-evidence", response_model=S11FixedIncomeResponse)
def fixed_income_evidence(request: Request, position_snapshot_id: int, symbol: str,
                          yield_change: str, economic_as_of: str = Query(...),
                          knowledge_as_of: str | None = None, scope: str = "personal"):
    return _invoke(request, "fixed_income_evidence", scope=scope,
        position_snapshot_id=position_snapshot_id, symbol=symbol, yield_change=yield_change,
        economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)


@router.post("/analysis/benchmark", response_model=S11BenchmarkResponse)
def benchmark(request: Request, body: S11BenchmarkRequest):
    return _invoke(request, "benchmark_analysis", **body.model_dump())


@router.get("/performance/benchmark-evidence", response_model=S11BenchmarkResponse)
def benchmark_evidence(request: Request, review_id: int, start_quote_id: int, end_quote_id: int,
                       economic_as_of: str = Query(...), knowledge_as_of: str | None = None,
                       scope: str = "personal"):
    return _invoke(request, "benchmark_evidence", evidence_service=True, scope=scope,
        review_id=review_id, start_quote_id=start_quote_id, end_quote_id=end_quote_id,
        economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)


@router.post("/analysis/tax-facts", response_model=S11TaxFactsResponse)
def tax_facts(request: Request, body: S11TaxFactsRequest):
    return _invoke(request, "tax_facts", **body.model_dump())


@router.get("/performance/realized-trade", response_model=S11TaxFactsResponse)
def realized_trade(request: Request, buy_relation_id: int, sell_relation_id: int,
                   economic_as_of: str = Query(...), knowledge_as_of: str | None = None,
                   scope: str = "personal", lot_review_id: int | None = None):
    return _invoke(request, "realized_trade", evidence_service=True, scope=scope,
        buy_relation_id=buy_relation_id, sell_relation_id=sell_relation_id,
        economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of, lot_review_id=lot_review_id)


@router.post("/performance/lot-reviews", response_model=S11PeriodReviewResponse)
def lot_review(request: Request, body: S11LotReviewRequest):
    return _invoke(request,"confirm_lot_review",evidence_service=True,
        actor=str(request.state.identity["user_id"]),**body.model_dump())


@router.post("/performance/period-reviews", response_model=S11PeriodReviewResponse)
def period_review(request: Request, body: S11PeriodReviewRequest):
    return _invoke(request, "confirm_period_review", evidence_service=True,
        actor=str(request.state.identity["user_id"]), **body.model_dump())


@router.get("/performance/period-reviews/{review_id}", response_model=S11ReviewedReturnsResponse)
def reviewed_returns(request: Request, review_id: int, economic_as_of: str = Query(...),
                     knowledge_as_of: str | None = None, scope: str = "personal"):
    return _invoke(request, "reviewed_returns", evidence_service=True, scope=scope,
        review_id=review_id, economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)


@router.get("/investment/transition", response_model=S11TransitionResponse)
def transition(request: Request, prior_snapshot_id: int, current_snapshot_id: int,
               instrument_id: int, economic_as_of: str = Query(...),
               knowledge_as_of: str | None = None, scope: str = "personal"):
    return _invoke(request, "snapshot_transition", evidence_service=True, scope=scope,
        prior_snapshot_id=prior_snapshot_id, current_snapshot_id=current_snapshot_id,
        instrument_id=instrument_id, economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of)


@router.post("/decisions/{decision_id}/events", response_model=S11DecisionEventResponse)
def decision_event(request: Request, decision_id: int, body: S11DecisionEventRequest):
    return _invoke(request, "append_decision_event", evidence_service=True,
        actor=str(request.state.identity["user_id"]), decision_id=decision_id, **body.model_dump())
