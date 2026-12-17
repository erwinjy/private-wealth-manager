"""Opt-in optimized read projection; frozen S12-S14 routes retain contracts."""
from typing import Literal
from fastapi import APIRouter,Request,Query
from src.api.s14_app import create_s14_app,ViewData,PreferenceKey
from src.api.schemas import ApiModel
from src.api.app import ERROR_RESPONSES
from src.application.services.ob_services import OBApplicationService

class LearningAlert(ApiModel):
    key:PreferenceKey
    event_id:int
    reason:Literal['STALE_LEARNED_HINT','LEARNING_DRIFT_REVIEW_REQUIRED']

class OBViewData(ViewData):
    alerts:list[LearningAlert]
    status:Literal['AVAILABLE','REVIEW_REQUIRED']
    policy_version:Literal['OB_PREFERENCE_SAFETY_V1']
    stale_after_days:Literal[30]

class OBViewEnvelope(ApiModel):data:OBViewData

def create_ob_app(db,*,secret_root,allowed_origins,registry=None,secrets=None,external_gateway=None):
    app=create_s14_app(db,secret_root=secret_root,allowed_origins=allowed_origins,registry=registry,secrets=secrets,external_gateway=external_gateway)
    service=OBApplicationService(db);app.state.ob_service=service
    app.version='1.0.0-rc32';app.state.candidate='PrivateWealthManager-1.0-RC32'
    router=APIRouter(prefix='/ob',tags=['Optimized read-only preference projection'])
    @router.get('/preferences',response_model=OBViewEnvelope)
    def preferences(request:Request,economic_as_of:str,knowledge_as_of:str,scope:str='personal',
                    instruction_key:PreferenceKey|None=None,instruction_value:str|None=Query(default=None,max_length=64)):
        who=request.state.identity
        return {'data':service.preferences(scope=scope,authorized_scope=who['financial_scope'],actor=str(who['user_id']),
            economic_as_of=economic_as_of,knowledge_as_of=knowledge_as_of,
            instructions={instruction_key:instruction_value} if instruction_key is not None else None)}
    app.include_router(router,responses=ERROR_RESPONSES);return app
