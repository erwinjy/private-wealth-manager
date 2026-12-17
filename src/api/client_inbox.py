"""Shared inbox routes delegate to the existing statement ingestion contract."""
from typing import Literal
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from src.api.app import ERROR_RESPONSES
from src.api.errors import idempotency_conflict, not_found, review_required, unsupported, validation
from src.application.services.client_inbox import ClientInboxService

router = APIRouter(tags=['Shared inbox review'])

class Receipt(BaseModel):
    item_id: int
    filename_safe: str
    account_id: int
    content_hash: str
    mime_type: str
    size: int
    received_at: str
    status: str

class InboxPage(BaseModel):
    items: list[Receipt]
    next_cursor: int | None

class InboxResponse(BaseModel):
    data: InboxPage

class InboxIntent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    item_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=256)
    source_reference: str = Field(min_length=1, max_length=256)
    recorded_at: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=128)

class InboxConfirm(InboxIntent):
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    explicit_confirmation: Literal[True]
    confirm_balance_anchors: bool

class InboxPreview(BaseModel):
    item_id: int
    kind: Literal['STATEMENT_PDF', 'PORTFOLIO_JSON']
    record_count: int
    balance_anchor_count: int
    status: str
    diagnostics: list[str]
    adapter: str
    confirmation_supported: bool
    source_file_sha256: str
    fingerprint: str
    writes_database: Literal[False]
    auto_posted: Literal[False]

class InboxPreviewResponse(BaseModel):
    data: InboxPreview

class InboxResult(BaseModel):
    source_evidence_id: int
    duplicate: bool
    replayed: bool
    status: str
    source_event_count: int
    canonical_event_count: int
    ledger_entry_count: int
    balance_anchor_count: int
    auto_posted: Literal[False]

class InboxResultResponse(BaseModel):
    data: InboxResult

def invoke(request, method, **kwargs):
    try:
        return {'data': getattr(request.app.state.client_inbox, method)(
            identity=getattr(request.state, 'identity', None), **kwargs)}
    except LookupError as exc:
        raise not_found('household receipt unavailable') from exc
    except ValueError as exc:
        if str(exc) == 'IDEMPOTENCY_CONFLICT': raise idempotency_conflict('receipt confirmation conflicts') from exc
        if str(exc) == 'PREVIEW_CHANGED_REVIEW_REQUIRED': raise review_required('receipt changed; preview again') from exc
        if str(exc).startswith('UNSUPPORTED'): raise unsupported('this source cannot be confirmed by the available adapter') from exc
        # Do not export parser exceptions containing private source rows/account names.
        raise validation('source preview or confirmation failed; verify source format, integrity and explicit fields') from exc

@router.get('/client/inbox', response_model=InboxResponse)
def items(request: Request, cursor: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=50)):
    return invoke(request, 'items', cursor=cursor, limit=limit)

@router.post('/client/inbox/preview', response_model=InboxPreviewResponse)
def preview(request: Request, body: InboxIntent):
    return invoke(request, 'preview', intent=body.model_dump())

@router.post('/client/inbox/confirm', response_model=InboxResultResponse)
def confirm(request: Request, body: InboxConfirm):
    return invoke(request, 'confirm', intent=body.model_dump(exclude={'fingerprint','explicit_confirmation','confirm_balance_anchors'}),
                  fingerprint=body.fingerprint, explicit_confirmation=body.explicit_confirmation,
                  confirm_balance_anchors=body.confirm_balance_anchors)

def attach_inbox_operations(app):
    app.state.client_inbox = ClientInboxService(app.state.service.db)
    app.include_router(router, responses=ERROR_RESPONSES)
