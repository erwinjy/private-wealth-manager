"""Explicit user correction intent; no model-owned write tool."""
from datetime import datetime
from typing import Literal
from fastapi import APIRouter,Header,Request
from pydantic import Field,field_validator,StrictBool
from src.ai_gateway.contracts import aware
from src.api.s12_app import create_s12_app
from src.api.schemas import ApiModel,DecimalString,ProposalPayload,ProposalImpact,CorrectionConfirmData
from src.api.app import ERROR_RESPONSES
from src.api.errors import conflict
from src.infrastructure.s06.secrets import FileSecretStore
from src.application.services.s13_services import CANDIDATE,S13ApplicationService

class PreviewRequest(ApiModel):
    text:str=Field(min_length=1,max_length=2000)
    reason:str=Field(min_length=1,max_length=1000)
    scope:str='personal'
    @field_validator('text','reason')
    @classmethod
    def nonblank(cls,v):
        if not v.strip():raise ValueError('Explicit nonblank intent/reason required')
        return v.strip()

class Evidence(ApiModel):
    reference:str=Field(min_length=1,max_length=500)
    kind:Literal['USER_REVIEW','STATEMENT','SOURCE_EVIDENCE']
    @field_validator('reference')
    @classmethod
    def nonblank(cls,v):
        if not v.strip():raise ValueError('Evidence reference cannot be blank')
        return v.strip()

class ConfirmRequest(ApiModel):
    scope:str='personal'
    preview_token:str=Field(min_length=20,max_length=40000)
    diff_fingerprint:str=Field(pattern='^[A-F0-9]{64}$')
    confirmed:StrictBool
    reason:str=Field(min_length=1,max_length=1000)
    recorded_at:datetime
    evidence:Evidence
    expected_revision:int=Field(ge=0,strict=True)
    @field_validator('recorded_at')
    @classmethod
    def time(cls,v):aware(v);return v
    @field_validator('reason')
    @classmethod
    def nonblank(cls,v):
        if not v.strip():raise ValueError('Reason cannot be blank')
        return v.strip()

class Before(ApiModel):
    transaction_id:int
    economic_root_transaction_id:int
    event_type:str
    amount:DecimalString
    currency:str
    effective_at:str
    recorded_at:str
    position_type:Literal['TRANSACTION','RECEIVABLE','PAYABLE','PROPOSAL']
    position_id:int
    stored_remaining:DecimalString|None

class Diff(ApiModel):
    before:Before
    economic_effective_at:str
    after:ProposalPayload
    impact:ProposalImpact
    proposal_type:str
    state:str

class PreviewData(ApiModel):
    status:Literal['READY_TO_CONFIRM','REVIEW_REQUIRED']
    classification:Literal['USER_INTENT_NOT_FINANCIAL_FACT']
    financial_writes:Literal[0]
    diff:Diff
    diff_fingerprint:str
    preview_token:str
    expires_at:str
    candidate:str
    confirmation_required:Literal[True]

class PreviewEnvelope(ApiModel):data:PreviewData

class ConfirmData(CorrectionConfirmData):
    diff_fingerprint:str
    classification:Literal['CORE_CONFIRMED_CORRECTION']
    effective_at:str
    recorded_at:str

class ConfirmEnvelope(ApiModel):data:ConfirmData

class CapabilityData(ApiModel):
    capability:Literal['ai.conversational_correction']
    parser:Literal['CONSTRAINED_LOCAL_USER_GRAMMAR']
    ambiguous_requires_review:Literal[True]
    model_financial_write_tools:Literal[False]
    accounting_authority:Literal['EXISTING_CORE_CORRECTION']
    preview_writes:Literal[False]
    confirm_requires_user:Literal[True]
    schema_version:Literal[14]

class CapabilityEnvelope(ApiModel):data:CapabilityData

def create_s13_app(db,*,secret_root,allowed_origins,registry=None,secrets=None,external_gateway=None):
    app=create_s12_app(db,secret_root=secret_root,allowed_origins=allowed_origins,registry=registry,secrets=secrets,external_gateway=external_gateway)
    service=S13ApplicationService(db,signing_key=FileSecretStore(secret_root).read('session_signing_key'),outbox=app.state.service.outbox)
    app.state.s13_service=service;app.version='1.0.0-rc30-repair2';app.state.candidate=CANDIDATE
    router=APIRouter(prefix='/s13/corrections',tags=['Explicit conversational correction'])
    @router.get('/capabilities',response_model=CapabilityEnvelope)
    def capabilities():
        return {'data':{'capability':'ai.conversational_correction','parser':'CONSTRAINED_LOCAL_USER_GRAMMAR',
            'ambiguous_requires_review':True,'model_financial_write_tools':False,'accounting_authority':'EXISTING_CORE_CORRECTION',
            'preview_writes':False,'confirm_requires_user':True,'schema_version':14}}
    @router.post('/preview',response_model=PreviewEnvelope)
    def preview(payload:PreviewRequest,request:Request):
        identity=request.state.identity
        return {'data':service.preview(payload.model_dump(mode='json'),authorized_scope=identity['financial_scope'],actor=str(identity['user_id']))}
    @router.post('/confirm',response_model=ConfirmEnvelope)
    def confirm(payload:ConfirmRequest,request:Request,key:str=Header(alias='Idempotency-Key',min_length=8,max_length=128)):
        identity=request.state.identity
        if payload.expected_revision!=identity['revision']:raise conflict('Server authorization revision changed')
        return {'data':service.confirm(payload.model_dump(mode='json'),authorized_scope=identity['financial_scope'],actor=str(identity['user_id']),idempotency_key=key)}
    app.include_router(router,responses=ERROR_RESPONSES)
    return app
