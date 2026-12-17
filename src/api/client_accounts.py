"""Typed thin account operational routes; no SQL or accounting in handlers."""
from typing import Literal
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from src.api.errors import idempotency_conflict, not_found, validation, review_required
from src.api.app import ERROR_RESPONSES
from src.application.services.client_accounts import ClientAccountsService

router = APIRouter(tags=['Shared account maintenance'])

class AccountItem(BaseModel):
    id: int
    name: str
    alias: str | None
    platform: str
    institution_type: str
    account_type: str
    currency: str
    owner_id: int
    active: bool
    note: str
    scope: str
    quality: Literal['UNKNOWN']
    semantics: Literal['CURRENT_OPERATIONAL_METADATA_NOT_BALANCE_OR_HISTORICAL_TRUTH']
    metadata_fingerprint: str

class AccountPage(BaseModel):
    items: list[AccountItem]
    next_cursor: int | None

class AccountsResponse(BaseModel):
    data: AccountPage

class AccountResponse(BaseModel):
    data: AccountItem

class AccountIntent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: Literal['CREATE', 'RENAME']
    account_id: int | None = Field(default=None, gt=0)
    owner_id: int | None = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=128)
    alias: str = Field(max_length=128)
    note: str = Field(max_length=1024)
    platform: str | None = Field(default=None, max_length=128)
    institution_type: str | None = Field(default=None, max_length=128)
    account_type: str | None = Field(default=None, max_length=128)
    currency: str | None = Field(default=None, max_length=3)
    expected_state: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    reason: str = Field(min_length=1, max_length=256)
    source_reference: str = Field(min_length=1, max_length=256)
    recorded_at: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=128)

class AccountConfirm(AccountIntent):
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')
    explicit_confirmation: Literal[True]

class AccountPreview(BaseModel):
    fingerprint: str
    operation: Literal['CREATE', 'RENAME']
    is_financial_truth: Literal[False]
    quality: Literal['MANUAL_CONFIRMED']

class AccountPreviewResponse(BaseModel):
    data: AccountPreview

class AccountResult(BaseModel):
    account_id: int
    is_financial_truth: Literal[False]
    quality: Literal['MANUAL_CONFIRMED']
    replayed: bool

class AccountResultResponse(BaseModel):
    data: AccountResult

def invoke(request, method, **kwargs):
    try:
        return {'data': getattr(request.app.state.client_accounts, method)(
            identity=getattr(request.state, 'identity', None), **kwargs)}
    except LookupError as exc:
        raise not_found('household account unavailable') from exc
    except ValueError as exc:
        if str(exc) == 'IDEMPOTENCY_CONFLICT':
            raise idempotency_conflict('account request key reused with different intent') from exc
        if str(exc) == 'ACCOUNT_METADATA_CHANGED_REVIEW_REQUIRED':
            raise review_required('account changed after preview; review a fresh preview') from exc
        raise validation(str(exc)) from exc

@router.get('/client/accounts', response_model=AccountsResponse)
def accounts(request: Request, cursor: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=50)):
    return invoke(request, 'accounts', cursor=cursor, limit=limit)

@router.get('/client/accounts/{account_id}', response_model=AccountResponse)
def account(request: Request, account_id: int):
    return invoke(request, 'accounts', account_id=account_id)

@router.post('/client/accounts/preview', response_model=AccountPreviewResponse)
def preview(request: Request, body: AccountIntent):
    return invoke(request, 'preview', intent=body.model_dump())

@router.post('/client/accounts/confirm', response_model=AccountResultResponse)
def confirm(request: Request, body: AccountConfirm):
    return invoke(request, 'confirm', intent=body.model_dump(exclude={'fingerprint', 'explicit_confirmation'}),
                  fingerprint=body.fingerprint, explicit_confirmation=body.explicit_confirmation)

def attach_account_operations(app):
    app.state.client_accounts = ClientAccountsService(app.state.service.db)
    app.include_router(router, responses=ERROR_RESPONSES)
