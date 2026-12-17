"""Thin authenticated routes. No shell, SQL, Docker or process calls."""
from typing import Literal
from fastapi import APIRouter,Request,Depends
from pydantic import BaseModel,ConfigDict
from src.api.app import ERROR_RESPONSES
from src.api.errors import unsupported,not_found,conflict,idempotency_conflict,validation
from src.application.services.native_operations import NativeOperationsService
from src.operations.contracts import Intent,Proof,Refused
from src.operations.release_contract import parse,UpdateRefused


class Event(BaseModel):
    model_config=ConfigDict(extra='forbid')
    seq:int
    phase:str
    result:str
    proof:Proof|None=None


class Job(BaseModel):
    model_config=ConfigDict(extra='forbid')
    job_id:str
    status:Literal['QUEUED','RUNNING','RECOVERY_REQUIRED','PASS','BLOCKED','ROLLED_BACK','ROLLBACK_FAILED','CANCELLED']
    phase:int
    total_phases:int
    error:str|None
    operation:str
    events:list[Event]
    automatic_rollback:bool


class HistoryRow(BaseModel):
    id:str
    status:str
    phase:int
    error:str|None


class AvailableVersion(BaseModel):
    release_id:str
    manifest_sha256:str
    signature_verified:Literal[True]


class Status(BaseModel):
    model_config=ConfigDict(extra='forbid')
    current_version:str
    agent_version:str|None=None
    available_version:AvailableVersion|None
    rollback_manifest_sha256:str|None=None
    nas_status:Literal['VERIFIED','UNVERIFIED','UNAVAILABLE']
    operations_agent:Literal['ONLINE','OFFLINE','NOT_CONFIGURED']
    can_operate:bool
    supported_commands:list[str]
    last_backup:Proof|None
    last_restore_verification:Proof|None
    last_test_result:Proof|None
    health:Literal['PASS','FAIL','UNVERIFIED']
    current_job:Job|None
    history:list[HistoryRow]
    normal_user_shell_required:Literal[False]
    break_glass_only:Literal[True]
    business_schema:Literal[14]
    reason:str|None=None


class StatusResponse(BaseModel):data:Status
class JobResponse(BaseModel):data:Job


class ProgressReceipt(BaseModel):
    model_config=ConfigDict(extra='forbid')
    job_id:str
    endpoint:str
    token:str
    expires_at_epoch:int
    read_only:Literal[True]


class Receipt(BaseModel):
    job_id:str
    replayed:bool
    status:str
    progress_access:ProgressReceipt|None=None


class ReceiptResponse(BaseModel):data:Receipt
router=APIRouter(tags=['NAS-native operations and update control plane'])


def invoke(request,method,*args):
    try:
        return {'data':getattr(request.app.state.native_operations,method)(getattr(request.state,'identity',None),*args)}
    except Refused as e:
        if e.code in ('OPERATIONS_ADMIN_DENIED','OPERATION_NOT_FOUND'):raise not_found('operation unavailable') from e
        if e.code=='IDEMPOTENCY_CONFLICT':raise idempotency_conflict('operation approval conflicts') from e
        if e.code=='OPERATIONS_BUSY':raise conflict('an operation is already running') from e
        if e.code in ('OPERATIONS_AGENT_NOT_ENROLLED','OPERATIONS_AGENT_UNAVAILABLE','UNSUPPORTED_OPERATION','UNENROLLED_OPERATION_STEP'):
            raise unsupported('NAS native operation is not available; no shell fallback will be executed',reason=e.code) from e
        raise validation('operation refused',reason=e.code) from e


@router.get('/admin/operations',response_model=StatusResponse)
def status(request:Request):return invoke(request,'status',request.app.version)


async def unique_payload(request:Request):
    raw=await request.body()
    if len(raw)>4096:raise validation('operation payload too large')
    try:parse(raw)
    except UpdateRefused:raise validation('operation JSON must be unique, finite and valid') from None


@router.post('/admin/operations',response_model=ReceiptResponse,dependencies=[Depends(unique_payload)])
def submit(request:Request,body:Intent):
    response=invoke(request,'submit',body.model_dump(mode='json'))
    access=getattr(request.app.state,'operations_progress_access',None)
    if access is not None:
        actor,household=request.app.state.native_operations.authorized(request.state.identity)
        response['data']['progress_access']=access.issue(actor,household,response['data']['job_id'])
    return response


@router.get('/admin/operations/jobs/{job_id}',response_model=JobResponse)
def job(request:Request,job_id:str):return invoke(request,'job',job_id)


def attach_native_operations(app,*,client=None,admin_grants=(),progress_access=None):
    if hasattr(app.state,'native_operations'):raise RuntimeError('native operations already attached')
    app.state.native_operations=NativeOperationsService(client,admin_grants)
    app.state.operations_progress_access=progress_access
    app.include_router(router,responses=ERROR_RESPONSES)
    from src.api.native_operations_progress import attach_progress_issuance
    attach_progress_issuance(app,progress_access)
    app.openapi_schema=None
    return app
