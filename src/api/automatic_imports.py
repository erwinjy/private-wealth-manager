"""Authenticated, household-scoped platform confirmation and processing status."""
from typing import Literal
from fastapi import APIRouter,Query,Request
from fastapi.responses import FileResponse
from pydantic import BaseModel,ConfigDict,Field
from src.api.errors import conflict,not_found,validation
from src.application.services.automatic_imports import AutomaticImportService
from src.application.services.client_accounts import ClientAccountsService
from src.application.services.client_first_member import ClientFirstMemberService
from src.importers.automatic_sources import platform_code

router=APIRouter(tags=['Platform-confirmed automatic imports'])

class Correction(BaseModel):
    model_config=ConfigDict(extra='forbid')
    amount:str|None=Field(default=None,max_length=32)
    occurred_at:str|None=Field(default=None,max_length=64)
    external_id:str|None=Field(default=None,min_length=8,max_length=80)
    event_type:Literal['INCOME','CASH_EXPENSE','REFUND','INTERNAL_TRANSFER']|None=None
    payment_account_id:int|None=Field(default=None,gt=0)
    counterpart_account_id:int|None=Field(default=None,gt=0)

class Submit(BaseModel):
    model_config=ConfigDict(extra='forbid')
    item_ids:list[int]=Field(min_length=1,max_length=20)
    platform:str=Field(min_length=1,max_length=128)
    account_id:int|None=Field(default=None,gt=0)
    effective_date:str|None=Field(default=None,pattern=r'^\d{4}-\d{2}-\d{2}$')
    corrections:dict[str,Correction]=Field(default_factory=dict,max_length=100)
    retry:bool=False
    confirm_platform_and_sync:Literal[True]

class ReceiveStart(BaseModel):
    model_config=ConfigDict(extra='forbid')
    platform:str=Field(min_length=1,max_length=128)
    account_id:int|None=Field(default=None,gt=0)
    connection:Literal['home_wifi','tailscale']='home_wifi'
    confirm_platform_and_sync:Literal[True]

def invoke(request,method,**kwargs):
    try:return {'data':getattr(request.app.state.automatic_imports,method)(identity=getattr(request.state,'identity',None),**kwargs)}
    except LookupError as exc:raise not_found('找不到当前家庭的文件或账户。') from exc
    except ValueError as exc:
        messages={
            'PLATFORM_ACCOUNT_REQUIRED':'这个平台还没有可用账户，请先添加账户。',
            'ACCOUNT_SELECTION_REQUIRED':'这个平台有多个账户，请选择文件所属账户。',
            'PROCESSING_ALREADY_STARTED':'文件正在处理中，请等待本次结果。',
            'IMPORTED_SOURCE_REASSIGNMENT_REQUIRES_CORRECTION':'文件已有同步记录，不能直接更换平台或归属账户。请在纠错中处理。',
            'IMPORTED_RECORD_REQUIRES_CORRECTION':'这条记录已经同步。如需更改，请使用纠错，避免重复记账。',
        }
        code=str(exc)
        if code in ('PROCESSING_ALREADY_STARTED','IMPORTED_SOURCE_REASSIGNMENT_REQUIRES_CORRECTION','IMPORTED_RECORD_REQUIRES_CORRECTION'):
            raise conflict(messages[code],reason=code) from exc
        raise validation(messages.get(code,'文件或补充信息未通过检查，请核对后重试。'),reason=code if code in messages else 'IMPORT_VALIDATION_FAILED') from exc

@router.get('/client/imports/platforms')
def platforms(request:Request):return invoke(request,'platforms')

@router.get('/client/imports')
def page(request:Request,cursor:int=Query(0,ge=0),limit:int=Query(50,ge=1,le=50)):
    return invoke(request,'page',cursor=cursor,limit=limit)

@router.get('/client/imports/items/{item_id}')
def detail(request:Request,item_id:int):return invoke(request,'detail',item_id=item_id)

@router.post('/client/imports/submit')
def submit(request:Request,body:Submit):
    return invoke(request,'submit',**body.model_dump(exclude={'confirm_platform_and_sync'},exclude_none=True))

@router.post('/client/imports/receive-sessions')
def receive_start(request:Request,body:ReceiveStart):
    identity=ClientAccountsService.identity(getattr(request.state,'identity',None))
    imports=request.app.state.automatic_imports
    with imports.db.session() as s:
        ClientFirstMemberService.binding(s,identity)
        choices=[a for a in imports.accounts(s,identity) if platform_code(a.platform)==body.platform]
        if body.account_id is not None:choices=[a for a in choices if a.id==body.account_id]
        if not choices:raise validation('这个平台还没有可用账户，请先添加账户。',reason='PLATFORM_ACCOUNT_REQUIRED')
        if len(choices)!=1:raise validation('这个平台有多个账户，请选择文件所属账户。',reason='ACCOUNT_SELECTION_REQUIRED')
        account_id=choices[0].id
    value=request.app.state.service.create_receive_session(account_id=account_id,connection=body.connection)
    request.app.state.service._receive_sessions[value['session_id']]['platform_import_authorization']={
        'identity':{k:identity[k] for k in ('household_id','financial_scope','user_id')},
        'platform':body.platform,'account_id':account_id}
    return {'data':value}

@router.get('/client/imports/items/{item_id}/source')
def source(request:Request,item_id:int):
    service=request.app.state.automatic_imports
    identity=ClientAccountsService.identity(getattr(request.state,'identity',None))
    try:
        with service.db.session() as s:
            ClientFirstMemberService.binding(s,identity)
            row=service.inbox.receipt(s,identity,item_id);path,meta=service.inbox.path(row)
            mime=meta['mime_type']
            if mime not in ('image/png','image/jpeg','image/webp','application/pdf'):
                mime='application/octet-stream'
            return FileResponse(path,media_type=mime,filename=meta['filename'],content_disposition_type='inline',
                headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
    except LookupError as exc:raise not_found('找不到当前家庭的文件。') from exc
    except ValueError as exc:raise validation('原文件校验未通过。') from exc

def attach_automatic_imports(app,*,parser=None):
    if hasattr(app.state,'automatic_imports'):raise RuntimeError('automatic imports already attached')
    app.state.automatic_imports=AutomaticImportService(app.state.service.db,parser=parser)
    # Extend only the receive-format adapter; the financial core is unchanged.
    from src.application.services.s04_services import INBOX_ALLOWED_TYPES
    INBOX_ALLOWED_TYPES.update({'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':'.xlsx',
                                'application/vnd.ms-excel':'.xls'})
    original_receive=app.state.service.receive_inbox_file
    def receive(session_id,token,*,filename,mime_type,content_base64,account_id=None):
        from pathlib import Path
        name=Path(filename)
        if name.name==filename and name.suffix.lower()=='.jpeg' and mime_type=='image/jpeg':
            filename=name.with_suffix('.jpg').name
        if mime_type in ('application/octet-stream',''):
            mime_type=next((kind for kind,suffix in INBOX_ALLOWED_TYPES.items() if suffix==Path(filename).suffix.lower()),mime_type)
        result=original_receive(session_id,token,filename=filename,mime_type=mime_type,
                                content_base64=content_base64,account_id=account_id)
        authorization=app.state.service._receive_sessions[session_id].get('platform_import_authorization')
        if authorization and mime_type!='application/json':
            try:
                app.state.automatic_imports.submit(item_ids=[result['item_id']],**authorization)
            except Exception:
                # Receipt acceptance is already durable. Never report it as a
                # failed upload and provoke a second transfer. The inbox keeps
                # its "confirm platform" action if queueing was interrupted.
                pass
        return result
    app.state.service.receive_inbox_file=receive
    app.include_router(router)
    app.openapi_schema=None
    return app
