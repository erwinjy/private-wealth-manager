"""Opt-in thin, typed NAS RD endpoints; no paths, owners or scopes from callers."""
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from src.api.app import ERROR_RESPONSES
from src.api.errors import idempotency_conflict, not_found, review_required, validation
from src.application.services.client_rd_transfer import ClientRDTransferService

class RDTransferIntent(BaseModel):
    model_config=ConfigDict(extra='forbid')
    bundle_json:str=Field(min_length=1,max_length=8*1024*1024)
    expected_bundle_sha256:str=Field(pattern=r'^[a-fA-F0-9]{64}$')
    reason:str=Field(min_length=1,max_length=256)
    source_reference:str=Field(min_length=1,max_length=256)
    recorded_at:str=Field(min_length=1,max_length=64)
    idempotency_key:str=Field(min_length=12,max_length=128)
    import_run_id:str=Field(min_length=1,max_length=128)
    confirm_existing_fact:bool

class RDTransferConfirm(RDTransferIntent):
    fingerprint:str=Field(pattern=r'^[a-f0-9]{64}$')
    explicit_confirmation:Literal[True]
    confirm_household_ownership:Literal[True]

class RDTransferPreviewData(BaseModel):
    fingerprint:str
    bundle_sha256:str
    source_rows:int
    account_aliases:int
    existing_fact_count:int
    financial_facts_to_confirm:int
    ownership:Literal['HOUSEHOLD_NOT_ERWIN_PERSONAL']
    status:Literal['REVIEW_REQUIRED']
    writes_database:Literal[False]
    auto_posted:Literal[False]
    knowledge_policy:Literal['ORIGIN_PRESERVED_IN_AUDIT_NAS_KNOWLEDGE_AT_CURRENT_CONFIRMATION']

class RDTransferPreviewResponse(BaseModel):data:RDTransferPreviewData

class RDTransferResultData(BaseModel):
    source_evidence_id:int
    source_rows:int
    account_aliases:int
    confirmed_facts:int
    status:Literal['RD_ONBOARDING_CONFIRMED']
    replayed:bool
    auto_posted:Literal[False]
    balance_quality:Literal['REVIEW_REQUIRED']
    ownership:Literal['HOUSEHOLD_NOT_ERWIN_PERSONAL']

class RDTransferResponse(BaseModel):data:RDTransferResultData

router=APIRouter(tags=['Authenticated RD household onboarding'])

class RDTransferContextData(BaseModel):
    target_binding:str
    format:Literal['PWOS_RD_TRANSFER_V1']
    ownership:Literal['HOUSEHOLD_NOT_ERWIN_PERSONAL']
class RDTransferContextResponse(BaseModel):data:RDTransferContextData

def invoke(request,method,**kwargs):
    try:
        return {'data':getattr(request.app.state.client_rd_transfer,method)(
            identity=getattr(request.state,'identity',None),**kwargs)}
    except LookupError as exc:
        raise not_found('authenticated household unavailable') from exc
    except (ValueError,TypeError,KeyError,ArithmeticError,RecursionError) as exc:
        if str(exc)=='IDEMPOTENCY_CONFLICT':raise idempotency_conflict('RD request key conflicts') from exc
        if str(exc)=='RD_OPERATIONAL_EXTENSION_REQUIRED':raise review_required('RD operational migration required before onboarding') from exc
        # Never export parser errors, CSV rows, identifiers or amounts.
        raise validation('RD package, history or explicit confirmation is invalid; no partial import accepted') from exc

@router.get('/client/rd-transfer/context',response_model=RDTransferContextResponse)
def context(request:Request):return invoke(request,'context')

@router.post('/client/rd-transfer/preview',response_model=RDTransferPreviewResponse)
def preview(request:Request,body:RDTransferIntent):
    return invoke(request,'preview',intent=body.model_dump())

@router.post('/client/rd-transfer/confirm',response_model=RDTransferResponse)
def confirm(request:Request,body:RDTransferConfirm):
    return invoke(request,'confirm',intent=body.model_dump(exclude={'fingerprint','explicit_confirmation','confirm_household_ownership'}),
                  fingerprint=body.fingerprint,explicit_confirmation=body.explicit_confirmation,
                  confirm_household_ownership=body.confirm_household_ownership)

def attach_rd_transfer(app):
    if hasattr(app.state,'client_rd_transfer'):raise RuntimeError('RD adapter already attached')
    app.state.client_rd_transfer=ClientRDTransferService(app.state.service.db)
    app.include_router(router,responses=ERROR_RESPONSES)
    from src.application.services.client_metadata import ClientMetadataService
    app.state.client_application_manifest={**app.state.client_application_manifest,
        'candidate':'PrivateWealthManager-1.0-RC34.8-rd-nas-adapter',
        'application_version':'1.0.0-rc34.8','input_baseline':'RC34.7'}
    app.state.client_metadata=ClientMetadataService(app.state.service.db,app.state.client_application_manifest)
    app.version='1.0.0-rc34.8'
    app.state.candidate='PrivateWealthManager-1.0-RC34.8-rd-nas-adapter'
    app.openapi_schema=None
    return app

def build_app():
    from src.api.client_operations import build_app as parent_factory
    return attach_rd_transfer(parent_factory())
