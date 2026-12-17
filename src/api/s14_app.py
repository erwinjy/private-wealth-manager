"""Authenticated local preference APIs; inherits unchanged S06-S13 boundaries."""
from typing import Literal
from fastapi import APIRouter,Request,Header,Query
from pydantic import Field,StrictBool,StrictInt,field_validator
from src.api.schemas import ApiModel,DecimalString
from src.api.app import ERROR_RESPONSES
from src.api.errors import conflict
from src.api.s13_app import create_s13_app
from src.application.services.s14_services import S14ApplicationService,CANDIDATE
from src.personal_learning.contracts import timestamp

PreferenceKey=Literal['report_detail','category_review','expense_category_hint','correction_habit','investment_style','decision_style','avoid_leverage','locale']
Action=Literal['OBSERVE','EXPLICIT','CANDIDATE','EVALUATION','PROMOTE','DISABLE']

class CommandRequest(ApiModel):
    action:Action
    scope:str='personal'
    preference_key:PreferenceKey
    value:str|None=None
    source_kind:Literal['USER_FEEDBACK','CORE_CORRECTION']|None=None
    correction_event_id:StrictInt|None=None
    candidate_id:StrictInt|None=None
    evaluation_id:StrictInt|None=None
    holdout_ids:list[StrictInt]|None=Field(default=None,max_length=100)
    training_economic_as_of:str|None=None
    training_knowledge_as_of:str|None=None
    source_reference:str=Field(min_length=1,max_length=128)
    effective_at:str
    recorded_at:str
    reason:str=Field(min_length=1,max_length=1000)
    confirmed:StrictBool
    expected_revision:StrictInt=Field(ge=1)
    @field_validator('effective_at','recorded_at','training_economic_as_of','training_knowledge_as_of')
    @classmethod
    def time(cls,v):return timestamp(v) if v is not None else None
    @field_validator('reason')
    @classmethod
    def reason_required(cls,v):
        if not v.strip():raise ValueError('Explicit nonblank reason required')
        return v.strip()

class Provenance(ApiModel):
    source_reference:str
    request_hash:str
    parent_id:int|None

class CommandData(ApiModel):
    event_id:int
    kind:Action
    preference_key:PreferenceKey
    value:str
    effective_at:str
    recorded_at:str
    provenance:Provenance
    evaluation_passed:bool|None
    confidence:DecimalString|None
    classification:Literal['PREFERENCE_NOT_FINANCIAL_FACT']
    financial_writes:Literal[0]
    idempotent_replay:bool

class CommandEnvelope(ApiModel):data:CommandData

class Preference(ApiModel):
    key:PreferenceKey
    value:str
    authority:Literal['CURRENT_EXPLICIT_INSTRUCTION','EXPLICIT_USER','EVALUATED_LEARNED_HINT']
    confidence:DecimalString
    event_id:int|None
    provenance:Provenance|None

class ViewData(ApiModel):
    classification:Literal['PREFERENCE_NOT_FINANCIAL_FACT']
    preferences:list[Preference]
    economic_as_of:str
    knowledge_as_of:str
    financial_writes:Literal[0]
    ips_changed:Literal[False]
    provider_live_claim:Literal[False]

class ViewEnvelope(ApiModel):data:ViewData

class CapabilityData(ApiModel):
    capability:Literal['ai.learning']
    evaluation_before_promotion:Literal[True]
    explicit_instruction_precedence:Literal[True]
    disable_supported:Literal[True]
    financial_write_tools:Literal[False]
    ips_authority:Literal[False]
    core_schema:Literal[14]
    operational_extension:Literal[1]

class CapabilityEnvelope(ApiModel):data:CapabilityData

def create_s14_app(db,*,secret_root,allowed_origins,registry=None,secrets=None,external_gateway=None):
    service=S14ApplicationService(db)
    app=create_s13_app(db,secret_root=secret_root,allowed_origins=allowed_origins,registry=registry,secrets=secrets,external_gateway=external_gateway)
    app.state.s14_service=service;app.version='1.0.0-rc31';app.state.candidate=CANDIDATE
    router=APIRouter(prefix='/s14',tags=['Evaluated personal preferences'])
    @router.get('/capabilities',response_model=CapabilityEnvelope)
    def capabilities():return {'data':{'capability':'ai.learning','evaluation_before_promotion':True,'explicit_instruction_precedence':True,
        'disable_supported':True,'financial_write_tools':False,'ips_authority':False,'core_schema':14,'operational_extension':1}}
    @router.post('/learning',response_model=CommandEnvelope)
    def command(payload:CommandRequest,request:Request,key:str=Header(alias='Idempotency-Key',min_length=8,max_length=128)):
        who=request.state.identity
        if payload.expected_revision!=who['revision']:raise conflict('Authorization revision changed')
        return {'data':service.command(payload.action,payload.model_dump(mode='json',exclude_none=True),authorized_scope=who['financial_scope'],
            actor=str(who['user_id']),idempotency_key=key)}
    @router.get('/preferences',response_model=ViewEnvelope)
    def preferences(request:Request,economic_as_of:str,knowledge_as_of:str,scope:str='personal',
                    instruction_key:PreferenceKey|None=None,instruction_value:str|None=Query(default=None,max_length=64)):
        who=request.state.identity
        instructions={instruction_key:instruction_value} if instruction_key is not None else None
        return {'data':service.view(scope=scope,authorized_scope=who['financial_scope'],actor=str(who['user_id']),
            economic_as_of=economic_as_of,knowledge_as_of=knowledge_as_of,instructions=instructions)}
    app.include_router(router,responses=ERROR_RESPONSES);return app
