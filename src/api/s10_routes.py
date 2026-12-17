"""Thin S10 routes: validated input -> application service -> typed JSON."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Query, Request

from src.api.errors import idempotency_conflict, not_found, validation
from src.api.schemas import (
    S10AttentionActionRequest, S10AttentionActionResponse,
    S10AttentionResponse, S10BudgetCreateRequest, S10BudgetMutationResponse,
    S10BudgetsResponse, S10CapabilitiesResponse, S10CoverageGapResponse,
    S10ForecastResponse,
    S10GoalCreateRequest, S10GoalMutationResponse, S10GoalsResponse,
    S10MemberCreateRequest, S10MemberMutationResponse, S10MembersResponse,
    S10PoliciesResponse, S10PolicyCreateRequest, S10PolicyMutationResponse,
)
from src.api.serialization import serialize


router = APIRouter(tags=["S10 planning and protection"])


@router.get("/s10/capabilities", response_model=S10CapabilitiesResponse)
def s10_capabilities():
    path = Path(__file__).resolve().parents[2] / "S10_CAPABILITY_MANIFEST.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("candidate") != "PrivateWealthManager-1.0-RC25":
        raise RuntimeError("S10 capability manifest identity mismatch")
    return {"data": payload}


def _invoke(request: Request, name: str, **kwargs):
    try:
        return {"data": serialize(getattr(request.app.state.s10_service, name)(**kwargs))}
    except LookupError as exc:
        raise not_found(str(exc)) from exc
    except ValueError as exc:
        if str(exc) == "IDEMPOTENCY_CONFLICT":
            raise idempotency_conflict("attention action idempotency key conflicts") from exc
        raise validation(str(exc)) from exc


@router.post("/household/members", response_model=S10MemberMutationResponse)
def create_member(request: Request, body: S10MemberCreateRequest):
    return _invoke(request, "register_member", **body.model_dump())


@router.get("/household/members", response_model=S10MembersResponse)
def members(request: Request, economic_as_of: str = Query(...),
            knowledge_as_of: str | None = None, scope: str = "personal",
            limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "members", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.post("/planning/goals", response_model=S10GoalMutationResponse)
def create_goal(request: Request, body: S10GoalCreateRequest):
    return _invoke(request, "create_goal", **body.model_dump())


@router.get("/planning/goals", response_model=S10GoalsResponse)
def goals(request: Request, economic_as_of: str = Query(...),
          knowledge_as_of: str | None = None, scope: str = "personal",
          limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "goals", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.post("/planning/budgets", response_model=S10BudgetMutationResponse)
def create_budget(request: Request, body: S10BudgetCreateRequest):
    return _invoke(request, "create_budget", **body.model_dump())


@router.get("/planning/budgets", response_model=S10BudgetsResponse)
def budgets(request: Request, economic_as_of: str = Query(...),
            knowledge_as_of: str | None = None, scope: str = "personal",
            limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "budgets", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.get("/planning/cashflow-forecast", response_model=S10ForecastResponse)
def forecast(request: Request, economic_as_of: str = Query(...),
             month: str = Query(...), knowledge_as_of: str | None = None,
             scope: str = "personal", currency: str = "CNY"):
    return _invoke(request, "forecast", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, month=month, currency=currency)


@router.post("/protection/insurance", response_model=S10PolicyMutationResponse)
def create_policy(request: Request, body: S10PolicyCreateRequest):
    return _invoke(request, "create_policy", **body.model_dump())


@router.get("/protection/insurance", response_model=S10PoliciesResponse)
def policies(request: Request, economic_as_of: str = Query(...),
             knowledge_as_of: str | None = None, scope: str = "personal",
             limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0)):
    return _invoke(request, "policies", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.get("/protection/coverage-gap", response_model=S10CoverageGapResponse)
def coverage_gap(request: Request, person_id: int = Query(..., ge=1),
                 economic_as_of: str = Query(...), knowledge_as_of: str | None = None,
                 scope: str = "personal", currency: str = "CNY"):
    return _invoke(request, "coverage_gap", scope=scope, person_id=person_id,
                   economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
                   currency=currency)


@router.get("/attention-queue", response_model=S10AttentionResponse)
def attention(request: Request, economic_as_of: str = Query(...),
              knowledge_as_of: str | None = None, scope: str = "personal",
              limit: int = Query(100, ge=1, le=200), cursor: str | None = None):
    return _invoke(request, "attention", scope=scope, economic_as_of=economic_as_of,
                   knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)


@router.post("/attention-queue/actions", response_model=S10AttentionActionResponse)
def attention_action(request: Request, body: S10AttentionActionRequest):
    return _invoke(request, "act_on_attention", **body.model_dump())
