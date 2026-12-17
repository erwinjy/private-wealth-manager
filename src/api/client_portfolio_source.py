"""Explicit source-evidence API; does not replace the frozen inbox contract."""
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from src.api.app import ERROR_RESPONSES
from src.api.client_inbox import InboxIntent
from src.api.errors import idempotency_conflict, not_found, review_required, validation
from src.application.services.client_portfolio_source import ClientPortfolioSourceService

router = APIRouter(tags=['Portfolio source evidence confirmation'])

class PortfolioSourcePreview(BaseModel):
    item_id: int
    source_file_sha256: str
    snapshot_date: str
    currency: Literal['CNY']
    portfolio_total: str = Field(pattern=r'^\d+(\.\d+)?$')
    account_count: int
    product_count: int
    status: Literal['REVIEW_REQUIRED']
    classification_status: Literal['ESTIMATED']
    date_precision: Literal['DAY']
    writes_database: Literal[False]
    auto_posted: Literal[False]
    is_financial_truth: Literal[False]
    fingerprint: str

class PortfolioSourcePreviewResponse(BaseModel):
    data: PortfolioSourcePreview

class PortfolioSourceConfirm(InboxIntent):
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    explicit_confirmation: Literal[True]
    confirm_household_source: Literal[True]

class PortfolioSourceResult(BaseModel):
    source_evidence_id: int
    duplicate: bool
    replayed: bool
    status: Literal['SOURCE_EVIDENCE_CONFIRMED']
    classification_status: Literal['ESTIMATED']
    is_financial_truth: Literal[False]
    auto_posted: Literal[False]
    canonical_event_count: Literal[0]
    ledger_entry_count: Literal[0]

class PortfolioSourceResponse(BaseModel):
    data: PortfolioSourceResult

def invoke(request, method, **kwargs):
    try:
        return {'data': getattr(request.app.state.client_portfolio_source, method)(
            identity=getattr(request.state, 'identity', None), **kwargs)}
    except LookupError as exc:
        raise not_found('household source unavailable') from exc
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError) as exc:
        if str(exc) == 'IDEMPOTENCY_CONFLICT': raise idempotency_conflict('source confirmation conflicts') from exc
        if str(exc) in {'PREVIEW_CHANGED_REVIEW_REQUIRED', 'PARTIAL_SOURCE_HISTORY_REVIEW_REQUIRED'}:
            raise review_required('source identity/history requires review') from exc
        # Never return source text, names, filesystem paths or parser exceptions.
        raise validation('invalid source or explicit confirmation fields') from exc

@router.post('/client/portfolio-source/preview', response_model=PortfolioSourcePreviewResponse)
def preview(request: Request, body: InboxIntent):
    return invoke(request, 'preview', intent=body.model_dump())

@router.post('/client/portfolio-source/confirm', response_model=PortfolioSourceResponse)
def confirm(request: Request, body: PortfolioSourceConfirm):
    return invoke(request, 'confirm', intent=body.model_dump(exclude={
        'fingerprint', 'explicit_confirmation', 'confirm_household_source'}),
        fingerprint=body.fingerprint, explicit_confirmation=body.explicit_confirmation,
        confirm_household_source=body.confirm_household_source)

def attach_portfolio_source_operations(app):
    app.state.client_portfolio_source = ClientPortfolioSourceService(app.state.service.db)
    app.include_router(router, responses=ERROR_RESPONSES)
