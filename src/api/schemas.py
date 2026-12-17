"""Closed Pydantic contracts for the RC10 local application API."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator,
)

DecimalString = Annotated[str, Field(
    pattern=r"^-?(?:0|[1-9]\d*)(?:\.\d+)?$",
    description="Exact base-10 financial value serialized as a JSON string; never a binary float.",
    examples=["850.01"],
)]
ErrorCode = Literal[
    "VALIDATION_ERROR", "REVIEW_REQUIRED", "RECONCILIATION_CONTRADICTION",
    "NOT_FOUND", "CONFLICT", "CORRECTION_TARGET_CONFLICT",
    "IDEMPOTENCY_CONFLICT", "UNSUPPORTED_CAPABILITY",
    "INSUFFICIENT_EVIDENCE", "INTERNAL_ERROR",
]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ReadModel(ApiModel):
    """Closed public read model; runtime extras are contract violations."""


class ValidationIssue(ApiModel):
    type: str
    loc: list[str | int]
    msg: str


class TargetReference(ApiModel):
    target_type: str | None = None
    transaction_id: int | None = None
    position_type: str | None = None
    position_id: int | None = None
    proposal_id: int | None = None


class ErrorDetails(ApiModel):
    errors: list[ValidationIssue] | None = None
    key: str | None = None
    operation: str | None = None
    supported_modes: list[str] | None = None
    position_id: int | None = None
    proposal_id: int | None = None
    transaction_id: int | None = None
    source_id: int | None = None
    expected_target_version: str | None = None
    current_target_version: str | None = None
    target: TargetReference | None = None
    exception: str | None = None


class ErrorBody(ApiModel):
    code: ErrorCode
    message: str
    details: ErrorDetails = Field(default_factory=ErrorDetails)


class ErrorEnvelope(ApiModel):
    error: ErrorBody


class DataEnvelope(ApiModel):
    """Closed compatibility base; routes use concrete domain envelopes."""
    data: ReadModel


class AllocationItem(ApiModel):
    component_type: Literal["EXPENSE", "RECEIVABLE"]
    amount: DecimalString
    person_name: str = ""


class ConfirmationEvidence(ApiModel):
    source: str | None = None
    complete: bool | None = None
    reviewed: bool | None = None
    kind: str | None = None
    reference: str | None = None

    @model_validator(mode="after")
    def not_empty(self):
        if not any(value is not None for value in self.model_dump().values()):
            raise ValueError("evidence must not be empty")
        return self


class CorrectionPreviewRequest(ApiModel):
    kind: Literal["RECLASSIFICATION", "SETTLEMENT"] = "RECLASSIFICATION"
    transaction_id: int | None = None
    allocations: list[AllocationItem] | None = None
    scope: str = "personal"
    payer_account_id: int | None = None
    receivable_id: int | None = None
    receiving_account_id: int | None = None
    amount: DecimalString | None = None
    occurred_at: str | None = None
    model_name: str = "S04_API"


class GovernanceMixin(ApiModel):
    actor: str
    confirmation_evidence: ConfirmationEvidence = Field(
        validation_alias=AliasChoices("confirmation_evidence", "evidence"))
    recorded_at: str

    @field_validator("actor")
    @classmethod
    def actor_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("actor must not be blank")
        return value

    @field_validator("recorded_at")
    @classmethod
    def recorded_at_is_aware(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("recorded_at must be ISO-8601") from exc
        if parsed.tzinfo is None:
            raise ValueError("recorded_at must include a timezone")
        return value


class CorrectionConfirmRequest(GovernanceMixin):
    proposal_id: int | None = None
    preview_token: str | None = None
    preview_fingerprint: str | None = None
    confirmed: Literal[True]
    reason: str
    feedback_mode: Literal["ONE_TIME", "REMIND_SIMILAR", "RULE_CANDIDATE"] = "ONE_TIME"
    idempotency_key: str | None = None

    @field_validator("reason")
    @classmethod
    def reason_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("reason must not be blank")
        return value

    @model_validator(mode="after")
    def proposal_or_token(self):
        if self.proposal_id is None and self.preview_token is None:
            raise ValueError("proposal_id or preview_token is required")
        return self


class ReversalPreviewRequest(ApiModel):
    applied_proposal_id: int | None = None
    position_type: Literal["RECEIVABLE", "PAYABLE"] | None = None
    position_id: int | None = None
    actor: str
    reason: str

    @field_validator("actor", "reason")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("actor and reason must not be blank")
        return value

    @model_validator(mode="after")
    def target_is_unambiguous(self):
        legacy = self.applied_proposal_id is not None
        position = self.position_type is not None or self.position_id is not None
        if legacy == position or (position and (self.position_type is None or self.position_id is None)):
            raise ValueError("supply either applied_proposal_id or position_type plus position_id")
        return self


class ReversalConfirmRequest(GovernanceMixin):
    proposal_id: int | None = None
    preview_token: str | None = None
    preview_fingerprint: str | None = None
    confirmed: Literal[True]
    reason: str | None = None
    idempotency_key: str | None = None

    @field_validator("reason")
    @classmethod
    def optional_reason_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("reason must not be blank")
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def proposal_or_token(self):
        if self.proposal_id is None and self.preview_token is None:
            raise ValueError("proposal_id or preview_token is required")
        return self


class HealthData(ReadModel):
    status: str
    version: str
    candidate: str
    schema_version: int
    database_connectivity: str
    core_available: bool
    reason: str | None = None


class VersionData(ReadModel):
    application_version: str
    candidate: str
    core_baseline: str
    schema_contract: int = Field(alias="schema", serialization_alias="schema")
    schema_version: int
    api_version: str


class CapabilityItem(ReadModel):
    capability_id: str
    enabled: bool
    code_present: bool
    packaged: bool
    tested: bool
    platform: list[str]
    health: str
    last_verified_at: str
    route: str | None = None


class FutureStageCapabilities(ReadModel):
    react: bool
    nas: bool
    postgresql: bool
    iphone: bool
    market_data: bool
    ai_gateway: bool


class CapabilitiesData(ReadModel):
    candidate: str
    core_baseline: str
    schema_contract: int = Field(alias="schema", serialization_alias="schema")
    api_version: str
    capabilities: list[CapabilityItem]
    future_stage_capabilities: FutureStageCapabilities


class AccountProvenance(ReadModel):
    source: Literal["account_master"]
    source_ids: list[int]


class AccountItem(ReadModel):
    id: int
    name: str
    platform: str
    alias: str | None
    type: str
    institution_type: str
    ownership: str
    scope: str
    status: str
    currency: str
    as_of: str | None
    quality: str
    provenance: AccountProvenance


class AccountsData(ReadModel):
    items: list[AccountItem]
    count: int
    scope: str
    as_of: str | None


class LiabilityItem(ReadModel):
    """Read-only liability projection; unknown facts stay null/UNKNOWN."""
    liability_id: int
    display_name: str
    liability_type: str
    institution: str | None = None
    account_id: int | None = None
    currency: str
    balance: DecimalString | None = None
    balance_status: str
    quality: str
    apr: DecimalString | None = None
    apr_status: str
    due_date: str | None = None
    due_date_status: str
    minimum_payment: DecimalString | None = None
    minimum_payment_status: str
    owner: str
    scope: str
    as_of: str
    last_updated: str | None = None
    reconciliation_status: str
    source_summary: str


class LiabilitiesData(ReadModel):
    items: list[LiabilityItem]
    count: int
    total: DecimalString | None = None
    currency: str
    scope: str
    as_of: str
    quality: str
    source: str


class InboxReceiveSessionRequest(ApiModel):
    account_id: int | None = None
    ttl_seconds: int = Field(default=600, ge=1, le=1800)
    connection: Literal['home_wifi', 'tailscale'] = 'home_wifi'


class InboxReceiveSessionData(ReadModel):
    session_id: str
    token: str | None = None
    created_at: str
    expires_at: str
    status: Literal["ACTIVE", "EXPIRED", "REVOKED", "COMPLETED"]
    received_count: int = 0
    receive_url: str | None = None
    qr_image_data_url: str | None = None
    phone_reachable: bool = False
    host_summary: str | None = None
    configuration_status: Literal[
        "READY", "PWOS_RECEIVE_HOST_REQUIRED",
        "PHONE_REACHABLE_LAN_HOST_REQUIRED", "UNKNOWN",
    ] = "UNKNOWN"


class InboxReceiveFileRequest(ApiModel):
    filename: str
    mime_type: str
    content_base64: str
    account_id: int | None = None

    @field_validator("filename", "mime_type", "content_base64")
    @classmethod
    def non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("field must not be blank")
        return value


class InboxItem(ReadModel):
    item_id: int
    received_at: str
    source_kind: str
    filename_safe: str
    content_hash: str
    mime_type: str
    size: int
    status: Literal["RECEIVED", "REVIEW_REQUIRED", "UNSUPPORTED", "FAILED"]
    review_state: str
    account_id: int | None = None
    source_reference: str


class InboxItemsData(ReadModel):
    items: list[InboxItem]
    count: int


class InboxItemData(ReadModel):
    item: InboxItem


class InboxReceiveSessionResponse(ApiModel):
    data: InboxReceiveSessionData


class InboxItemResponse(ApiModel):
    data: InboxItemData


class InboxItemsResponse(ApiModel):
    data: InboxItemsData


class LedgerProvenance(ReadModel):
    transaction_id: int
    providers: list[str]


class LedgerItem(ReadModel):
    entry_id: int
    transaction_id: int
    effective_at: str
    recorded_at: str
    posted_at: str
    event_type: str
    account_code: str
    debit: DecimalString
    credit: DecimalString
    amount: DecimalString
    currency: str
    status: str
    quality: str
    provenance: LedgerProvenance


class LedgerData(ReadModel):
    items: list[LedgerItem]
    total: int
    page: int
    page_size: int
    economic_as_of: str
    knowledge_as_of: str | None
    truth_mode: str


class MoneyComponents(ReadModel):
    assets: DecimalString
    financial_assets: DecimalString
    non_financial_assets: DecimalString
    cash: DecimalString
    investment_assets: DecimalString
    receivables: DecimalString
    liabilities: DecimalString
    payables: DecimalString


class FinancialEvidenceItem(ReadModel):
    kind: str | None = None
    id: int | str | None = None
    valuation_id: int | None = None
    name: str | None = None
    amount: DecimalString | None = None
    value: DecimalString | None = None
    reason: str | None = None
    source: str | None = None
    as_of: str | None = None
    status: str | None = None


class LiabilityDetailData(LiabilityItem):
    repayment_history: list[FinancialEvidenceItem] = Field(default_factory=list)
    linked_account: str | None = None
    evidence: list[FinancialEvidenceItem] = Field(default_factory=list)


class FixedAssetTruthItem(ReadModel):
    id: int
    name: str
    asset_type: str
    market_value: DecimalString
    status: str
    as_of: str


class ObligationReconciliationItem(ReadModel):
    position_type: str
    position_id: int
    original_amount: DecimalString
    confirmed_settlement_total: DecimalString
    confirmed_reversal_total: DecimalString
    remaining_amount: DecimalString
    stored_remaining_amount: DecimalString
    ledger_balance: DecimalString
    reconciliation_mode: str
    stored_state_validated: bool
    status: str
    reason_code: str | None


class TruthProvenance(ReadModel):
    source: Literal["FinancialTruthService"]
    core_baseline: str
    quality: str


class FinancialTruthData(ReadModel):
    value: DecimalString
    components: MoneyComponents
    scope: str
    as_of: str
    economic_as_of: str
    knowledge_as_of: str | None
    truth_mode: str
    currency: str
    cash: DecimalString
    investment_assets: DecimalString
    other_assets: DecimalString
    financial_assets: DecimalString
    non_financial_assets: DecimalString
    investable_financial_assets: DecimalString
    fixed_assets: list[FixedAssetTruthItem]
    assets: DecimalString
    receivables: DecimalString
    liabilities: DecimalString
    payables: DecimalString
    net_worth: DecimalString
    unreconciled: DecimalString
    suspense: list[FinancialEvidenceItem]
    estimates: list[FinancialEvidenceItem]
    missing: list[FinancialEvidenceItem]
    stale: list[FinancialEvidenceItem]
    reconciliation_contradictions: list[ObligationReconciliationItem]
    contradictions: list[ObligationReconciliationItem]
    obligation_reconciliation_holds: bool
    identity_holds: bool
    status: str
    quality: str
    reconciliation_state: str
    provenance: TruthProvenance


class ReconciliationProvenance(ReadModel):
    source: str
    mode: str | None = None
    position_type: str | None = None
    position_id: int | None = None
    core_baseline: str | None = None
    quality: str | None = None


class ReconciliationData(ReadModel):
    position_type: str | None = None
    position_id: int | None = None
    original_amount: DecimalString | None = None
    confirmed_settlement_total: DecimalString | None = None
    confirmed_reversal_total: DecimalString | None = None
    remaining_amount: DecimalString | None = None
    stored_remaining_amount: DecimalString | None = None
    ledger_balance: DecimalString | None = None
    reconciliation_mode: str | None = None
    stored_state_validated: bool | None = None
    status: str
    reason_code: str | None = None
    reconciliation_state: str
    obligation_reconciliation_holds: bool
    value: DecimalString | None = None
    contradictions: list[ObligationReconciliationItem] = Field(default_factory=list)
    economic_as_of: str | None = None
    knowledge_as_of: str | None = None
    provenance: ReconciliationProvenance


class AttentionItem(ReadModel):
    kind: str
    status: str
    details: FinancialEvidenceItem | ObligationReconciliationItem


class AttentionRequiredData(ReadModel):
    status: str
    items: list[AttentionItem]
    count: int
    economic_as_of: str
    knowledge_as_of: str | None
    provenance: TruthProvenance


class WealthComponentProvenance(ReadModel):
    module_id: str
    updated_at: str | None


class WealthComponent(ReadModel):
    value: DecimalString | None
    status: str
    quality: str
    provenance: list[WealthComponentProvenance]


class FamilyWealthProvenance(ReadModel):
    source: Literal["FamilyWealthViewModelBuilder"]
    truth_mode: str
    source_quality: str


class FamilyWealthData(ReadModel):
    net_worth: DecimalString | None
    investable_assets: DecimalString | None
    cash: WealthComponent
    equities: WealthComponent
    bonds: WealthComponent
    gold: WealthComponent
    real_estate: WealthComponent
    retirement: WealthComponent
    provident_fund: WealthComponent
    liabilities: DecimalString | None
    data_quality: str
    alerts: list[str]
    attention_required: bool
    as_of: str
    knowledge_as_of: str | None
    provenance: FamilyWealthProvenance


class ReconciliationDecision(ObligationReconciliationItem):
    decision: str
    decision_reason: str | None


class ProposalPayload(ReadModel):
    original_transaction_id: int | None = None
    original_event_type: str | None = None
    original_category: str | None = None
    payer_account_id: int | None = None
    allocations: list[AllocationItem] | None = None
    receivable_id: int | None = None
    receiving_account_id: int | None = None
    amount: DecimalString | None = None
    occurred_at: str | None = None
    remaining_before: DecimalString | None = None
    remaining_after: DecimalString | None = None
    target_proposal_id: int | None = None
    correction_transaction_id: int | None = None
    effective_at: str | None = None
    reason: str | None = None
    position_type: str | None = None
    position_id: int | None = None
    source_transaction_id: int | None = None
    category: str | None = None
    currency: str | None = None


class ProposalImpact(ReadModel):
    net_worth: DecimalString | None = None
    income: DecimalString | None = None
    consumption: DecimalString | None = None
    receivables: DecimalString | None = None
    payables: DecimalString | None = None
    cash: DecimalString | None = None


class ProposalEvidence(ReadModel):
    transaction_status: str | None = None
    creation_relation_id: int | None = None
    reconciliation: ReconciliationDecision | None = None


class ProposalData(ReadModel):
    id: int
    scope: str
    transaction_id: int | None
    proposal_type: str
    payload: ProposalPayload
    impact: ProposalImpact
    evidence: ProposalEvidence
    model: str
    state: str
    ephemeral: bool | None = None


class CorrectionPreviewData(ReadModel):
    writes_database: Literal[False]
    status: str
    proposal: ProposalData
    preview_token: str
    preview_fingerprint: str
    target_version: str
    candidate: str
    token_version: int


class CorrectionConfirmData(ReadModel):
    status: str
    proposal: ProposalData
    idempotency_key: str
    confirmation_id: str
    idempotent_replay: bool
    preview_fingerprint: str | None = None


class ReversalPreviewData(ReadModel):
    writes_database: Literal[False]
    status: str
    proposal: ProposalData
    preview_token: str
    preview_fingerprint: str
    target_version: str
    candidate: str
    token_version: int


class HealthResponse(ApiModel):
    data: HealthData


class VersionResponse(ApiModel):
    data: VersionData


class CapabilitiesResponse(ApiModel):
    data: CapabilitiesData


class AccountsResponse(ApiModel):
    data: AccountsData


class LiabilitiesResponse(ApiModel):
    data: LiabilitiesData


class LiabilityDetailResponse(ApiModel):
    data: LiabilityDetailData


class LedgerResponse(ApiModel):
    data: LedgerData


class FinancialTruthResponse(ApiModel):
    data: FinancialTruthData


class ReconciliationResponse(ApiModel):
    data: ReconciliationData


class AttentionRequiredResponse(ApiModel):
    data: AttentionRequiredData


class FamilyWealthViewResponse(ApiModel):
    data: FamilyWealthData


class CorrectionPreviewResponse(ApiModel):
    data: CorrectionPreviewData


class CorrectionConfirmResponse(ApiModel):
    data: CorrectionConfirmData


class ReversalPreviewResponse(ApiModel):
    data: ReversalPreviewData


class ReversalConfirmResponse(ApiModel):
    data: CorrectionConfirmData


class S07IngestionItem(ReadModel):
    source_id: int
    provider: str
    external_id: str
    status: str
    review_state: str
    received_at: str
    payload_hash: str
    canonical_transaction_id: int | None = None
    economic_identity: str | None = None
    effective_at: str | None = None


class S07IngestionInboxData(ReadModel):
    items: list[S07IngestionItem]
    limit: int
    cursor: int | None = None
    next_cursor: int | None = None


class S07RecurringItem(ReadModel):
    pattern_key: str
    merchant_key: str
    direction: str
    currency: str
    cadence: str
    typical_amount: DecimalString
    amount_tolerance: DecimalString
    first_seen_at: str
    last_seen_at: str
    next_expected_start: str
    next_expected_end: str
    occurrence_count: int
    confidence: DecimalString
    status: str
    evidence_transaction_ids: list[int]
    computed_as_of: str
    state_recorded_at: str | None = None


class S07RecurringData(ReadModel):
    items: list[S07RecurringItem]
    limit: int
    cursor: int | None = None
    next_cursor: int | None = None
    source_row_count: int
    source_scan_count: int
    pattern_count: int
    as_of: str
    knowledge_as_of: str | None = None


class S07RecurringStateRequest(ApiModel):
    scope: str = "personal"
    status: Literal["CONFIRMED", "IGNORED"]
    actor: str
    reason: str
    recorded_at: str

    @field_validator("actor", "reason")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value must not be blank")
        return value.strip()


class S07RecurringStateData(ReadModel):
    pattern_key: str
    scope: str
    status: str
    actor: str
    reason: str
    recorded_at: str


class S07ReconciliationItem(ReadModel):
    code: str
    identity: str
    source_ids: list[str]
    canonical_ids: list[int]
    source_amount: DecimalString | None = None
    canonical_amount: DecimalString | None = None
    currency: str | None = None
    source_effective_at: str | None = None
    canonical_effective_at: str | None = None
    explanation: str
    item_id: int | None = None
    requires_review: bool


class S07ReconciliationData(ReadModel):
    items: list[S07ReconciliationItem]
    limit: int
    cursor: int | None = None
    next_cursor: int | None = None
    scope: str
    account_id: int | None = None
    as_of: str
    knowledge_as_of: str | None = None
    synthetic_balancing_entries: Literal[0]


class S07ReconciliationConfirmRequest(ApiModel):
    scope: str = "personal"
    canonical_transaction_id: int
    actor: str
    reason: str
    recorded_at: str

    @field_validator("actor", "reason")
    @classmethod
    def confirmation_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value must not be blank")
        return value.strip()


class S07ReconciliationConfirmData(ReadModel):
    status: str
    source_id: int
    canonical_transaction_id: int
    idempotent_replay: bool
    recorded_at: str


class S07IngestionInboxResponse(ApiModel):
    data: S07IngestionInboxData


class S07RecurringResponse(ApiModel):
    data: S07RecurringData


class S07RecurringStateResponse(ApiModel):
    data: S07RecurringStateData


class S07ReconciliationResponse(ApiModel):
    data: S07ReconciliationData


class S07ReconciliationConfirmResponse(ApiModel):
    data: S07ReconciliationConfirmData


class S08CapabilityItem(ReadModel):
    family: Literal[
        "market.cn", "market.fx", "market.gold", "market.fund_nav",
        "market.global_index", "market.fixed_income", "market.fund_holdings",
        "market.corporate_actions", "research.web",
    ]
    status: Literal["DISCONNECTED", "FIXTURE_ONLY"]
    live: Literal[False]
    accounting_authority: Literal[False]


class S08CapabilitiesResponse(ApiModel):
    data: list[S08CapabilityItem]


class S08ExternalFact(ReadModel):
    fact_id: str
    family: str
    key: str
    provider_id: str
    source_id: str
    source_reference: str
    observed_at: str
    recorded_at: str
    effective_at: str
    quality: Literal["OFFICIAL", "VERIFIED", "ESTIMATED", "PARTIAL", "UNKNOWN"]
    confidence: DecimalString
    value: DecimalString | None = None
    unit: str | None = None
    content_digest: str | None = None
    fixture: bool
    freshness: Literal["CURRENT", "STALE", "LATE_OBSERVATION"]


class S08ExternalData(ReadModel):
    family: str
    key: str
    status: Literal["DISCONNECTED", "FIXTURE_ONLY", "PARTIAL"]
    items: list[S08ExternalFact]
    limit: int
    cursor: int
    next_cursor: int | None = None
    scanned: int
    economic_as_of: str
    knowledge_as_of: str | None = None
    accounting_authority: Literal[False]


class S08ExternalDataResponse(ApiModel):
    data: S08ExternalData


class S09LiabilityLinks(ReadModel):
    status: Literal["UNKNOWN", "MANUAL_DECLARED", "REVIEW_REQUIRED"]
    liability_ids: list[int]


class S09RealAssetItem(ReadModel):
    id: int
    name: str
    asset_type: str
    asset_subtype: str
    owner_id: int
    scope: str
    currency: str
    purchase_date: str | None = None
    purchase_cost: DecimalString | None = None
    lifecycle: Literal["ACTIVE", "SOLD", "REVIEW_REQUIRED"]
    valuation_id: int | None = None
    valuation_as_of: str | None = None
    market_value: DecimalString | None = None
    market_value_low: DecimalString | None = None
    market_value_high: DecimalString | None = None
    valuation_sources: list[str]
    data_quality: str
    net_worth_contribution: DecimalString | None = None
    linked_liabilities: S09LiabilityLinks


class S09RealAssetsData(ReadModel):
    items: list[S09RealAssetItem]
    limit: int
    cursor: int
    next_cursor: int | None = None
    scanned: int
    scope: str
    currency: str
    economic_as_of: str
    knowledge_as_of: str | None = None
    truth_mode: Literal["HISTORICAL_KNOWLEDGE_TRUTH", "RESTATED_ECONOMIC_TRUTH"]


class S09RealAssetsResponse(ApiModel):
    data: S09RealAssetsData


class S09ValuationItem(ReadModel):
    id: int
    market_value: DecimalString
    delta_from_previous_economic_valuation: DecimalString | None = None
    valuation_trend: Literal["APPRECIATION", "DEPRECIATION", "UNCHANGED", "UNKNOWN"]
    market_value_low: DecimalString | None = None
    market_value_high: DecimalString | None = None
    valuation_status: str
    confidence_grade: str
    sources: list[str]
    evidence_status: Literal["AVAILABLE", "REVIEW_REQUIRED"]
    valuation_as_of: str
    recorded_at: str
    manual_override: bool


class S09ValuationHistoryData(ReadModel):
    asset_id: int
    items: list[S09ValuationItem]
    limit: int
    cursor: int
    next_cursor: int | None = None
    scanned: int
    economic_as_of: str
    knowledge_as_of: str | None = None


class S09ValuationHistoryResponse(ApiModel):
    data: S09ValuationHistoryData


# S10 operational evidence is not canonical Financial Truth. All declared
# money remains decimal-string JSON and all forecasts are explicitly marked.
S10Quality = Literal["MANUAL_CONFIRMED", "ESTIMATED", "REVIEW_REQUIRED"]


class S10MemberCreateRequest(ApiModel):
    scope: str = "personal"
    code: str
    display_name: str
    related_person_id: int
    relation_type: str
    beneficiary: bool
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str


class S10MemberMutation(ReadModel):
    person_id: int
    relationship_id: int
    scope: str
    evidence_quality: S10Quality


class S10MemberMutationResponse(ApiModel):
    data: S10MemberMutation


class S10MemberItem(ReadModel):
    id: int
    person_id: int
    code: str
    display_name: str
    related_person_id: int
    relation_type: str
    beneficiary: bool
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str


class S10MembersData(ReadModel):
    items: list[S10MemberItem]
    next_cursor: int | None = None
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None = None


class S10MembersResponse(ApiModel):
    data: S10MembersData


class S10GoalCreateRequest(ApiModel):
    scope: str = "personal"
    goal_key: str
    title: str
    goal_type: str
    person_id: int
    target_amount: DecimalString
    target_date: str
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str
    currency: str = "CNY"


class S10GoalMutation(ReadModel):
    id: int
    goal_key: str
    scope: str
    evidence_quality: S10Quality


class S10GoalMutationResponse(ApiModel):
    data: S10GoalMutation


class S10GoalItem(ReadModel):
    id: int
    goal_key: str
    title: str
    goal_type: str
    person_id: int
    target_amount: DecimalString
    target_date: str
    currency: str
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str


class S10GoalsData(ReadModel):
    items: list[S10GoalItem]
    next_cursor: int | None = None
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None = None


class S10GoalsResponse(ApiModel):
    data: S10GoalsData


class S10BudgetCreateRequest(ApiModel):
    scope: str = "personal"
    budget_key: str
    person_id: int
    category: str
    flow_kind: Literal["INCOME", "EXPENSE"]
    monthly_amount: DecimalString
    start_month: str
    end_month: str
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str
    currency: str = "CNY"


class S10BudgetMutation(ReadModel):
    id: int
    budget_key: str
    scope: str
    evidence_quality: S10Quality


class S10BudgetMutationResponse(ApiModel):
    data: S10BudgetMutation


class S10BudgetItem(ReadModel):
    id: int
    budget_key: str
    person_id: int
    category: str
    flow_kind: Literal["INCOME", "EXPENSE"]
    monthly_amount: DecimalString
    start_month: str
    end_month: str
    currency: str
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str


class S10BudgetsData(ReadModel):
    items: list[S10BudgetItem]
    next_cursor: int | None = None
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None = None


class S10BudgetsResponse(ApiModel):
    data: S10BudgetsData


class S10ForecastSource(ReadModel):
    budget_id: int
    quality: S10Quality
    source_reference: str


class S10ForecastData(ReadModel):
    status: Literal["FORECAST", "INSUFFICIENT_EVIDENCE", "REVIEW_REQUIRED"]
    reason: str | None = None
    truth_mode: Literal["FORWARD_ASSUMPTION_FORECAST"]
    month: str
    income: DecimalString | None = None
    expense: DecimalString | None = None
    net_cash_flow: DecimalString | None = None
    currency: str
    sources: list[S10ForecastSource]
    economic_as_of: str
    knowledge_as_of: str | None = None
    is_financial_truth: Literal[False]


class S10ForecastResponse(ApiModel):
    data: S10ForecastData


class S10PolicyCreateRequest(ApiModel):
    scope: str = "personal"
    policy_key: str
    insured_person_id: int
    beneficiary_person_id: int | None = None
    protection_type: str
    provider: str
    coverage_amount: DecimalString
    annual_premium: DecimalString | None = None
    currency: str = "CNY"
    coverage_start: str
    coverage_end: str | None = None
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str


class S10PolicyMutation(ReadModel):
    id: int
    policy_key: str
    scope: str
    evidence_quality: S10Quality


class S10PolicyMutationResponse(ApiModel):
    data: S10PolicyMutation


class S10PolicyItem(ReadModel):
    id: int
    policy_key: str
    insured_person_id: int
    beneficiary_person_id: int | None = None
    protection_type: str
    provider: str
    coverage_amount: DecimalString
    annual_premium: DecimalString | None = None
    currency: str
    coverage_start: str
    coverage_end: str | None = None
    source_reference: str
    evidence_quality: S10Quality
    effective_at: str
    recorded_at: str


class S10PoliciesData(ReadModel):
    items: list[S10PolicyItem]
    next_cursor: int | None = None
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None = None


class S10PoliciesResponse(ApiModel):
    data: S10PoliciesData


class S10CoverageGapData(ReadModel):
    status: Literal["UNKNOWN", "REVIEW_REQUIRED", "ESTIMATED"]
    reason: str
    declared_gap: DecimalString | None = None
    target: DecimalString | None = None
    declared_coverage: DecimalString | None = None
    person_id: int
    goal_ids: list[int] = Field(default_factory=list)
    policy_ids: list[int] = Field(default_factory=list)
    source_quality: list[S10Quality] = Field(default_factory=list)
    economic_as_of: str
    knowledge_as_of: str | None = None
    is_verified_coverage: Literal[False] = False


class S10CoverageGapResponse(ApiModel):
    data: S10CoverageGapData


class S10AttentionItem(ReadModel):
    item_key: str
    kind: Literal["CORE_FINANCIAL_REVIEW", "PROTECTION_REVIEW", "UPCOMING_OBLIGATION"]
    status: Literal["REVIEW_REQUIRED"]
    policy_id: int | None = None
    liability_id: int | None = None
    core_issue_count: int | None = None
    source_reference: str | None = None
    evidence_quality: S10Quality | None = None
    reason: str | None = None
    due_date: str | None = None
    action: Literal["DISMISS", "CONFIRM"] | None = None
    action_id: int | None = None


class S10AttentionData(ReadModel):
    items: list[S10AttentionItem]
    next_cursor: str | None = None
    scope: str
    economic_as_of: str
    knowledge_as_of: str | None = None
    core_attention_endpoint: Literal["/attention-required"]
    core_attention_included: bool


class S10AttentionResponse(ApiModel):
    data: S10AttentionData


class S10AttentionActionRequest(ApiModel):
    scope: str = "personal"
    item_key: str
    action: Literal["DISMISS", "CONFIRM"]
    actor: str
    reason: str
    evidence_reference: str
    effective_at: str
    recorded_at: str
    idempotency_key: str


class S10AttentionActionData(ReadModel):
    id: int
    item_key: str
    action: Literal["DISMISS", "CONFIRM"]
    idempotent_replay: bool


class S10AttentionActionResponse(ApiModel):
    data: S10AttentionActionData


class S10CapabilityItem(ReadModel):
    capability_id: Literal[
        "planning.goals", "planning.cashflow", "planning.budget",
        "protection.insurance", "user.attention",
    ]
    route: str
    code_present: Literal[True]
    enabled: Literal[True]
    tested: bool
    financial_truth_authority: Literal[False]


class S10CapabilitiesData(ReadModel):
    stage: Literal["S10"]
    candidate: Literal["PrivateWealthManager-1.0-RC25"]
    core_financial_schema: Literal[14]
    operational_extension_version: Literal[1]
    capabilities: list[S10CapabilityItem]
    limitations: list[str]


class S10CapabilitiesResponse(ApiModel):
    data: S10CapabilitiesData
