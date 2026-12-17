"""Opt-in shared-client adapter; existing S10 command routes remain unchanged."""
from typing import Literal
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from src.api.errors import idempotency_conflict, not_found, validation
from src.api.app import ERROR_RESPONSES
from src.application.services.client_people import ClientPeopleService
from src.application.services.client_first_member import ClientFirstMemberService
from src.application.services.client_metadata import ClientMetadataService
from pathlib import Path
import json


class PersonOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    code: str
    display_name: str


class PeoplePage(BaseModel):
    items: list[PersonOption]
    next_cursor: int | None
    semantics: Literal["CURRENT_OPERATIONAL_SELECTOR_NOT_FINANCIAL_TRUTH"]


class PeopleResponse(BaseModel):
    data: PeoplePage


router = APIRouter(tags=["Shared client operational selection"])


class FirstMemberIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1,max_length=128)
    display_name: str = Field(min_length=1,max_length=256)
    source_reference: str = Field(min_length=1,max_length=256)
    reason: str = Field(min_length=1,max_length=256)
    effective_at: str
    recorded_at: str
    idempotency_key: str = Field(min_length=1,max_length=128)


class FirstMemberConfirm(FirstMemberIntent):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    explicit_confirmation: Literal[True]


class FirstMemberPreviewData(BaseModel):
    fingerprint: str
    code: str
    display_name: str
    effective_at: str
    recorded_at: str
    evidence_quality: Literal["MANUAL_CONFIRMED"]
    is_financial_truth: Literal[False]


class FirstMemberPreviewResponse(BaseModel):
    data: FirstMemberPreviewData


class FirstMemberResult(BaseModel):
    person_id: int
    relationship_id: int
    audit_id: int
    scope: str
    evidence_quality: Literal["MANUAL_CONFIRMED"]
    is_financial_truth: Literal[False]
    replayed: bool


class FirstMemberResponse(BaseModel):
    data: FirstMemberResult


class ClientVersionData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: str
    application_version: str
    input_baseline: str
    infrastructure_candidate: str
    infrastructure_revision: str
    core_baseline: str
    core_schema: Literal[14]
    api_version: str


class ClientVersionResponse(BaseModel):
    data: ClientVersionData


@router.get('/version', response_model=ClientVersionResponse)
def client_version(request: Request):
    return {'data':request.app.state.client_metadata.version()}


def invoke_first_member(request, name, **kwargs):
    try:
        return {'data':getattr(request.app.state.client_first_member,name)(
            identity=getattr(request.state,'identity',None),**kwargs)}
    except LookupError as exc:
        raise not_found('authenticated household is unavailable') from exc
    except ValueError as exc:
        if str(exc)=='IDEMPOTENCY_CONFLICT':raise idempotency_conflict('initial member confirmation conflicts') from exc
        raise validation(str(exc)) from exc


@router.post('/client/first-member/preview', response_model=FirstMemberPreviewResponse)
def first_member_preview(request: Request, body: FirstMemberIntent):
    return invoke_first_member(request,'preview',intent=body.model_dump())


@router.post('/client/first-member/confirm', response_model=FirstMemberResponse)
def first_member_confirm(request: Request, body: FirstMemberConfirm):
    intent=body.model_dump(exclude={'fingerprint','explicit_confirmation'})
    return invoke_first_member(request,'confirm',intent=intent,fingerprint=body.fingerprint,
                              explicit_confirmation=body.explicit_confirmation)


@router.get("/client/people", response_model=PeopleResponse)
def people(request: Request, limit: int = Query(50, ge=1, le=50),
           cursor: int = Query(0, ge=0)):
    try:
        return {"data": request.app.state.client_people.people(
            identity=getattr(request.state, "identity", None), limit=limit, cursor=cursor)}
    except LookupError as exc:
        raise not_found("person selector unavailable") from exc
    except ValueError as exc:
        raise validation(str(exc)) from exc


def attach_client_operations(app):
    if hasattr(app.state, "client_people"):
        raise RuntimeError("client adapter already attached")
    app.state.client_people = ClientPeopleService(app.state.service.db)
    app.state.client_first_member = ClientFirstMemberService(app.state.service.db)
    path=Path(__file__).resolve().parents[2]/'CLIENT_APPLICATION_MANIFEST.json'
    manifest=ClientVersionData.model_validate({**json.loads(path.read_bytes()),'infrastructure_revision':'UNKNOWN'})
    app.state.client_application_manifest=manifest.model_dump(exclude={'infrastructure_revision'})
    app.state.client_metadata=ClientMetadataService(app.state.service.db,app.state.client_application_manifest)
    app.version=manifest.application_version
    app.state.candidate=manifest.candidate
    # Opt-in version adapter; inherited S06 factory and financial routes stay byte-identical.
    app.router.routes=[r for r in app.router.routes if getattr(r,'path',None)!='/version']
    app.include_router(router, responses=ERROR_RESPONSES)
    from src.api.client_accounts import attach_account_operations
    attach_account_operations(app)
    from src.api.client_inbox import attach_inbox_operations
    attach_inbox_operations(app)
    from src.api.client_portfolio import attach_portfolio_operations
    attach_portfolio_operations(app)
    from src.api.client_portfolio_source import attach_portfolio_source_operations
    attach_portfolio_source_operations(app)
    from src.api.client_report_export import attach_report_export_operations
    attach_report_export_operations(app)
    app.openapi_schema = None
    return app


def build_app():
    from src.api.s15_run import build_app as frozen_factory
    return attach_client_operations(frozen_factory())
