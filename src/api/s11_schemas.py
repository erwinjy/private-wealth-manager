"""Typed S11 response contracts. All monetary and return values are strings."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


DecimalString = Annotated[str, Field(
    pattern=r"^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$",
    description="Exact base-10 value serialized as a JSON string; never a JSON float")]


class S11Period(BaseModel):
    start_at: str
    end_at: str
    return_: DecimalString = Field(alias="return")
    source_id: str
    quality: str


class S11ReturnCalculation(BaseModel):
    status: str
    twr: DecimalString | None
    mwr: DecimalString | None
    periods: list[S11Period]
    reason: str | None
    mwr_reason: str | None = None


class S11Valuation(BaseModel):
    id: int
    as_of: str
    total: DecimalString | None
    status: str
    created_at: str
    method_version: str


class S11PortfolioData(BaseModel):
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None
    truth_mode: str
    items: list[S11Valuation]
    next_cursor: int | None
    calculation: S11ReturnCalculation
    accounting_authority: Literal[False]


class S11PortfolioResponse(BaseModel):
    data: S11PortfolioData


class S11PositionProvenance(BaseModel):
    snapshot_source: str
    snapshot_status: str
    position_id: int


class S11Position(BaseModel):
    position_id: int
    instrument_id: int
    instrument_name: str
    snapshot_id: int
    as_of: str
    market_value: DecimalString | None
    cost_basis: DecimalString | None
    realized_pnl: DecimalString | None
    unrealized_pnl: DecimalString | None
    status: str
    provenance: S11PositionProvenance


class S11PositionsData(BaseModel):
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None
    items: list[S11Position]
    next_cursor: int | None
    accounting_authority: Literal[False]


class S11PositionsResponse(BaseModel):
    data: S11PositionsData


class S11LifecycleItem(BaseModel):
    relation_id: int
    transaction_id: int
    action: str
    amount: DecimalString
    currency: str
    effective_at: str
    recorded_at: str
    status: str
    source_identity: str
    accounting_authority: Literal[False]


class S11LifecycleData(BaseModel):
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None
    items: list[S11LifecycleItem]
    next_cursor: int | None


class S11LifecycleResponse(BaseModel):
    data: S11LifecycleData


class S11CorporateActionItem(BaseModel):
    evidence_id: str
    source: str
    observed_at: str
    retrieved_at: str
    digest: str | None
    quality: str
    action_type: str
    ratio_or_amount: DecimalString | None
    effective_at: str
    recorded_at: str
    entitlement_status: str
    status: str
    ledger_effect: None


class S11CorporateActionsData(BaseModel):
    symbol: str
    provider_status: str
    items: list[S11CorporateActionItem]
    next_cursor: int | None
    accounting_authority: Literal[False]


class S11CorporateActionsResponse(BaseModel):
    data: S11CorporateActionsData


class S11HouseholdReportData(BaseModel):
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None
    net_worth: DecimalString | None
    status: str | None
    quality: str | None
    contradictions: list[dict[str, Any]]
    provenance: dict[str, Any]
    performance: S11ReturnCalculation
    tax_liability: None
    tax_status: str
    investment_positions: S11PositionsData
    investment_lifecycle: S11LifecycleData
    benchmark_status: str


class S11HouseholdReportResponse(BaseModel):
    data: S11HouseholdReportData


class S11DecisionData(BaseModel):
    decision_id: int
    scope: str
    economic_as_of: str | None = None
    knowledge_as_of: str | None = None
    model_suggestion: dict[str, Any] | None
    user_decision: list[dict[str, Any]]
    later_outcome: list[dict[str, Any]]
    next_cursor: int | None
    status: str
    accounting_authority: Literal[False]


class S11DecisionResponse(BaseModel):
    data: S11DecisionData


class S11Capability(BaseModel):
    capability_id: str
    status: str
    accounting_authority: Literal[False]
    limitations: str


class S11CapabilitiesData(BaseModel):
    candidate: str
    core_baseline: str
    capabilities: list[S11Capability]


class S11CapabilitiesResponse(BaseModel):
    data: S11CapabilitiesData


class S11FixedIncomeRequest(BaseModel):
    scope: str = "personal"
    market_value: DecimalString
    modified_duration: DecimalString
    yield_change: DecimalString
    source_ids: list[str] = Field(min_length=2)


class S11FixedIncomeData(BaseModel):
    scope: str
    first_order_price_change: DecimalString | None
    status: str
    method: str
    source_ids: list[str]
    source_validation: str
    accounting_authority: Literal[False]


class S11FixedIncomeResponse(BaseModel):
    data: S11FixedIncomeData


class S11BenchmarkRequest(BaseModel):
    scope: str = "personal"
    portfolio_return: DecimalString
    benchmark_start: DecimalString
    benchmark_end: DecimalString
    source_ids: list[str] = Field(min_length=2)
    start_at: str | None = None
    end_at: str | None = None
    recorded_at: str | None = None
    economic_as_of: str | None = None
    knowledge_as_of: str | None = None


class S11BenchmarkData(BaseModel):
    scope: str
    benchmark_return: DecimalString | None
    active_return: DecimalString | None
    start_at: str | None = None
    end_at: str | None = None
    recorded_at: str | None = None
    economic_as_of: str | None = None
    knowledge_as_of: str | None = None
    status: str
    source_ids: list[str]
    source_validation: str
    accounting_authority: Literal[False]


class S11BenchmarkResponse(BaseModel):
    data: S11BenchmarkData


class S11TaxFactsRequest(BaseModel):
    scope: str = "personal"
    proceeds: DecimalString
    cost_basis: DecimalString | None = None
    source_ids: list[str] = Field(min_length=1)


class S11TaxFactsData(BaseModel):
    scope: str
    realized: DecimalString | None
    unrealized: DecimalString | None
    status: str
    source_ids: list[str]
    source_validation: str
    tax_liability: None
    accounting_authority: Literal[False]


class S11TaxFactsResponse(BaseModel):
    data: S11TaxFactsData


class S11PeriodReviewRequest(BaseModel):
    scope: str = "personal"
    opening_id: int = Field(gt=0)
    closing_id: int = Field(gt=0)
    account_ids: list[int] = Field(min_length=1, max_length=200)
    source_ids: list[int] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1)
    recorded_at: str
    confirmed: Literal[True]
    idempotency_key: str = Field(min_length=8, max_length=128)


class S11PeriodReviewReceipt(BaseModel):
    review_id: int
    replayed: bool
    status: str
    accounting_authority: Literal[False]


class S11PeriodReviewResponse(BaseModel):
    data: S11PeriodReviewReceipt


class S11ReviewedReturnsData(BaseModel):
    review_id: int
    scope: str
    calculation: S11ReturnCalculation
    economic_as_of: str
    knowledge_as_of: str | None
    source_ids: list[int]
    flow_ids: list[int]
    recorded_at: str
    created_at: str
    accounting_authority: Literal[False]


class S11ReviewedReturnsResponse(BaseModel):
    data: S11ReviewedReturnsData


class S11TransitionData(BaseModel):
    scope: str
    instrument_id: int
    prior_snapshot_id: int
    current_snapshot_id: int
    action: Literal["ENTER", "ADD", "REDUCE", "EXIT", "REVIEW"]
    status: str
    quantity_before: DecimalString | None
    quantity_after: DecimalString | None
    effective_at: str
    recorded_at: str
    accounting_authority: Literal[False]
    meaning: str


class S11TransitionResponse(BaseModel):
    data: S11TransitionData


class S11DecisionEventRequest(BaseModel):
    scope: str = "personal"
    kind: Literal["USER_FEEDBACK", "OUTCOME_REVIEW"]
    payload: dict[str, Any]
    effective_at: str
    recorded_at: str
    reason: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=8, max_length=128)


class S11DecisionEventReceipt(BaseModel):
    event_id: int
    replayed: bool
    accounting_authority: Literal[False]


class S11DecisionEventResponse(BaseModel):
    data: S11DecisionEventReceipt


class S11LotReviewRequest(BaseModel):
    scope: str = "personal"
    buy_relation_id: int = Field(gt=0)
    sell_relation_id: int = Field(gt=0)
    instrument_id: int = Field(gt=0)
    quantity: DecimalString
    source_ids: list[int] = Field(min_length=2, max_length=200)
    reason: str = Field(min_length=1)
    recorded_at: str
    confirmed: Literal[True]
    full_lot: Literal[True]
    fees_included: Literal[True]
    idempotency_key: str = Field(min_length=8, max_length=128)
