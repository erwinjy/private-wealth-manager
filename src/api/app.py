"""FastAPI application for the S04 local application service."""
from __future__ import annotations

import os
import base64
from pathlib import Path
import threading
from typing import Annotated

from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from src.api.errors import ApiServiceError, not_found, validation
from src.api.schemas import (
    AccountsResponse, AttentionRequiredResponse, CapabilitiesResponse,
    CorrectionConfirmRequest, CorrectionConfirmResponse,
    CorrectionPreviewRequest, CorrectionPreviewResponse, ErrorEnvelope,
    FamilyWealthViewResponse, FinancialTruthResponse, HealthResponse,
    LedgerResponse, ReconciliationResponse, ReversalConfirmRequest,
    ReversalConfirmResponse, ReversalPreviewRequest, ReversalPreviewResponse,
    VersionResponse, LiabilitiesResponse, LiabilityDetailResponse,
    InboxReceiveSessionRequest, InboxReceiveSessionResponse,
    InboxReceiveFileRequest, InboxItemsResponse, InboxItemResponse,
    S07IngestionInboxResponse, S07RecurringResponse,
    S07RecurringStateRequest, S07RecurringStateResponse,
    S07ReconciliationResponse, S07ReconciliationConfirmRequest,
    S07ReconciliationConfirmResponse,
    S08CapabilitiesResponse, S08ExternalDataResponse,
    S09RealAssetsResponse, S09ValuationHistoryResponse,
)
from src.api.serialization import serialize
from src.application.services.s04_services import (
    API_VERSION, CANDIDATE, CORE_BASELINE, DEFAULT_HOST, SCHEMA_VERSION,
    S04ApplicationService,
)
from src.application.services.s07_services import S07ApplicationService
from src.application.services.s09_services import S09ApplicationService
from src.external_data.gateway import ExternalDataGateway
from src.db.database import Database


def _error_body(code: str, message: str, details: dict | None = None):
    return {"error": {"code": code, "message": message, "details": details or {}}}


ERROR_RESPONSES = {
    400: {"model": ErrorEnvelope, "description": "Typed application error"},
    404: {"model": ErrorEnvelope, "description": "Resource not found"},
    409: {"model": ErrorEnvelope, "description": "Conflict or review required"},
    422: {"model": ErrorEnvelope, "description": "Request validation error"},
    500: {"model": ErrorEnvelope, "description": "Internal operational error"},
}


def create_app(db: Database | None = None, *, data_path: str | Path | None = None,
               external_gateway: ExternalDataGateway | None = None) -> FastAPI:
    """Create an isolated local app instance.

    Importing this module never creates a database.  A caller that does not
    inject a ``Database`` gets the explicitly configured local path only when
    ``create_app`` is called, making tests and desktop launch deterministic.
    """
    if db is None:
        configured = data_path or os.getenv("PWM_API_DATA_DIR")
        path = Path(configured) if configured else Path("data") / "api" / "wealth.sqlite3"
        db = Database(path)
    service = S04ApplicationService(db)
    s07_service = S07ApplicationService(db)
    s09_service = S09ApplicationService(db)
    gateway = external_gateway if external_gateway is not None else ExternalDataGateway()
    app = FastAPI(
        title="Private Wealth Manager Local Application Service",
        version=API_VERSION,
        description=(
            "S04 local loopback API. Financial values are returned as Decimal strings; "
            "the deterministic RC7 core remains the source of truth."
        ),
        openapi_url="/openapi.json",
    )
    app.state.db = db
    app.state.service = service
    app.state.s07_service = s07_service
    app.state.s09_service = s09_service
    app.state.external_gateway = gateway
    app.state.candidate = CANDIDATE
    app.state.default_host = DEFAULT_HOST

    @app.exception_handler(ApiServiceError)
    async def api_error_handler(_: Request, exc: ApiServiceError):
        return JSONResponse(status_code=exc.status_code,
                            content=_error_body(exc.code, exc.message, serialize(exc.details)))

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(_: Request, exc: RequestValidationError):
        errors = []
        for item in exc.errors():
            errors.append({
                "type": str(item.get("type", "validation_error")),
                "loc": [str(part) if not isinstance(part, int) else part
                        for part in item.get("loc", ())],
                "msg": str(item.get("msg", "request validation failed")),
            })
        return JSONResponse(status_code=422, content=_error_body(
            "VALIDATION_ERROR", "request validation failed", {"errors": errors}))

    @app.exception_handler(Exception)
    async def internal_error_handler(_: Request, exc: Exception):
        # Keep operational details out of API responses.  Test and log callers
        # still get a stable typed INTERNAL_ERROR contract.
        return JSONResponse(status_code=500, content=_error_body(
            "INTERNAL_ERROR", "internal application service error", {
                "exception": type(exc).__name__,
            }))

    @app.get("/health", response_model=HealthResponse, responses=ERROR_RESPONSES)
    def health():
        return {"data": serialize(service.health())}

    @app.get("/version", response_model=VersionResponse, responses=ERROR_RESPONSES)
    def version():
        return {"data": serialize(service.version())}

    @app.get("/capabilities", response_model=CapabilitiesResponse, responses=ERROR_RESPONSES)
    def capabilities():
        return {"data": serialize(service.capabilities())}

    @app.get("/accounts", response_model=AccountsResponse, responses=ERROR_RESPONSES)
    def accounts(scope: str = "personal", as_of: str | None = None):
        return {"data": serialize(service.accounts(scope=scope, as_of=as_of))}

    @app.get("/liabilities", response_model=LiabilitiesResponse, responses=ERROR_RESPONSES)
    def liabilities(
        economic_as_of: str = Query(..., description="Economic cutoff with date or timezone-aware timestamp"),
        scope: str = "personal", currency: str = "CNY",
    ):
        return {"data": serialize(service.liabilities(
            economic_as_of=economic_as_of, scope=scope, currency=currency))}

    @app.get("/liabilities/{liability_id}", response_model=LiabilityDetailResponse,
              responses=ERROR_RESPONSES)
    def liability_detail(
        liability_id: int,
        economic_as_of: str = Query(..., description="Economic cutoff with date or timezone-aware timestamp"),
        scope: str = "personal", currency: str = "CNY",
    ):
        return {"data": serialize(service.liability_detail(
            liability_id, economic_as_of=economic_as_of, scope=scope, currency=currency))}

    @app.get("/ledger", response_model=LedgerResponse, responses=ERROR_RESPONSES)
    def ledger(
        economic_as_of: str = Query(..., description="Economic cutoff with date or timezone-aware timestamp"),
        knowledge_as_of: str | None = Query(None, description="Optional knowledge cutoff"),
        scope: str = "personal", currency: str = "CNY", account: str | None = None,
        entity_group_id: int | None = None, page: int = 1, page_size: int = 100,
    ):
        return {"data": serialize(service.ledger_view(
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
            scope=scope, currency=currency, account=account,
            entity_group_id=entity_group_id, page=page, page_size=page_size))}

    @app.get("/financial-truth", response_model=FinancialTruthResponse, responses=ERROR_RESPONSES)
    def financial_truth(
        economic_as_of: str = Query(...), knowledge_as_of: str | None = Query(None),
        scope: str = "personal", currency: str = "CNY",
    ):
        return {"data": serialize(service.financial_truth(
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
            scope=scope, currency=currency))}

    @app.get("/reconciliation", response_model=ReconciliationResponse, responses=ERROR_RESPONSES)
    def reconciliation(
        position_type: str | None = None, position_id: int | None = None,
        economic_as_of: str | None = None, knowledge_as_of: str | None = None,
        mode: str = "CURRENT_STATE_VALIDATION", scope: str = "personal", currency: str = "CNY",
    ):
        return {"data": serialize(service.reconciliation(
            position_type=position_type, position_id=position_id,
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
            mode=mode, scope=scope, currency=currency))}

    @app.get("/attention-required", response_model=AttentionRequiredResponse, responses=ERROR_RESPONSES)
    def attention_required(
        economic_as_of: str = Query(...), knowledge_as_of: str | None = Query(None),
        scope: str = "personal", currency: str = "CNY",
    ):
        return {"data": serialize(service.attention_required(
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
            scope=scope, currency=currency))}

    @app.get("/family-wealth-view", response_model=FamilyWealthViewResponse, responses=ERROR_RESPONSES)
    def family_wealth_view(
        economic_as_of: str = Query(...), knowledge_as_of: str | None = Query(None),
        scope: str = "personal", currency: str = "CNY",
    ):
        return {"data": serialize(service.family_wealth_view(
            economic_as_of=economic_as_of, knowledge_as_of=knowledge_as_of,
            scope=scope, currency=currency))}

    @app.post("/inbox/receive-sessions", response_model=InboxReceiveSessionResponse,
              responses=ERROR_RESPONSES)
    def create_receive_session(request: InboxReceiveSessionRequest | None = None):
        request = request or InboxReceiveSessionRequest()
        return {"data": serialize(service.create_receive_session(
            account_id=request.account_id, ttl_seconds=request.ttl_seconds,
            connection=request.connection))}

    @app.get("/inbox/receive-sessions/{session_id}", response_model=InboxReceiveSessionResponse,
             responses=ERROR_RESPONSES)
    def receive_session_status(
        session_id: str,
        receive_token: Annotated[str | None, Header(alias="X-Receive-Token")] = None,
    ):
        return {"data": serialize(service.receive_session_status(session_id, receive_token))}

    @app.post("/inbox/receive-sessions/{session_id}/files", response_model=InboxItemResponse,
              responses=ERROR_RESPONSES, openapi_extra={"requestBody": {"required": True,
                  "content": {"application/json": {"schema": {"$ref": "#/components/schemas/InboxReceiveFileRequest"}},
                               "multipart/form-data": {"schema": {"type": "object", "required": ["file"]}}}}})
    async def receive_file(
        session_id: str,
        request: Request,
        receive_token: Annotated[str | None, Header(alias="X-Receive-Token")] = None,
    ):
        if not receive_token:
            raise validation("X-Receive-Token is required")
        content_type = request.headers.get("content-type", "")
        try:
            if content_type.lower().startswith("multipart/"):
                form = await request.form()
                upload = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise validation("multipart field 'file' is required")
                raw = await upload.read()
                payload = InboxReceiveFileRequest(
                    filename=getattr(upload, "filename", "upload.bin"),
                    mime_type=getattr(upload, "content_type", None) or "application/octet-stream",
                    content_base64=base64.b64encode(raw).decode("ascii"),
                    account_id=int(form["account_id"]) if form.get("account_id") else None,
                )
            else:
                payload = InboxReceiveFileRequest.model_validate(await request.json())
        except ApiServiceError:
            raise
        except Exception as exc:
            raise validation("invalid receive file payload") from exc
        return {"data": {"item": serialize(service.receive_inbox_file(
            session_id, receive_token, filename=payload.filename,
            mime_type=payload.mime_type, content_base64=payload.content_base64,
            account_id=payload.account_id))}}

    @app.get("/inbox/items", response_model=InboxItemsResponse, responses=ERROR_RESPONSES)
    def inbox_items():
        return {"data": serialize(service.inbox_items())}

    @app.get("/inbox/items/{item_id}", response_model=InboxItemResponse,
             responses=ERROR_RESPONSES)
    def inbox_item(item_id: int):
        return {"data": serialize(service.inbox_item(item_id))}

    @app.post("/inbox/receive-sessions/{session_id}/revoke",
              response_model=InboxReceiveSessionResponse, responses=ERROR_RESPONSES)
    def revoke_receive_session(
        session_id: str,
        receive_token: Annotated[str | None, Header(alias="X-Receive-Token")] = None,
    ):
        if not receive_token:
            raise validation("X-Receive-Token is required")
        return {"data": serialize(service.revoke_receive_session(session_id, receive_token))}

    @app.post("/corrections/preview", response_model=CorrectionPreviewResponse,
              responses=ERROR_RESPONSES)
    def correction_preview(request: CorrectionPreviewRequest):
        return {"data": serialize(service.correction_preview(
            request.model_dump(exclude_none=True)))}

    @app.post("/corrections/confirm", response_model=CorrectionConfirmResponse,
              responses=ERROR_RESPONSES)
    def correction_confirm(
        request: CorrectionConfirmRequest,
        idempotency_header: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        payload = request.model_dump(exclude_none=True)
        key = idempotency_header or payload.get("idempotency_key")
        if idempotency_header and payload.get("idempotency_key") and \
                idempotency_header != payload["idempotency_key"]:
            raise validation("Idempotency-Key header and body disagree")
        return {"data": serialize(service.correction_confirm(payload, idempotency_key=key))}

    @app.post("/corrections/reversal-preview", response_model=ReversalPreviewResponse,
              responses=ERROR_RESPONSES)
    def reversal_preview(request: ReversalPreviewRequest):
        return {"data": serialize(service.reversal_preview(
            request.model_dump(exclude_none=True)))}

    @app.post("/corrections/reversal-confirm", response_model=ReversalConfirmResponse,
              responses=ERROR_RESPONSES)
    def reversal_confirm(
        request: ReversalConfirmRequest,
        idempotency_header: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ):
        payload = request.model_dump(exclude_none=True)
        key = idempotency_header or payload.get("idempotency_key")
        if idempotency_header and payload.get("idempotency_key") and \
                idempotency_header != payload["idempotency_key"]:
            raise validation("Idempotency-Key header and body disagree")
        return {"data": serialize(service.reversal_confirm(payload, idempotency_key=key))}

    @app.get("/s07/ingestion/inbox", response_model=S07IngestionInboxResponse,
             responses=ERROR_RESPONSES)
    def s07_ingestion_inbox(
        scope: str = "personal",
        limit: int = Query(100, ge=1, le=200),
        cursor: int | None = Query(None, ge=0),
    ):
        return {"data": serialize(s07_service.ingestion_inbox(
            scope=scope, limit=limit, cursor=cursor))}

    @app.get("/s07/recurring", response_model=S07RecurringResponse,
             responses=ERROR_RESPONSES)
    def s07_recurring(
        as_of: str = Query(..., description="Required timezone-aware analytical cutoff"),
        knowledge_as_of: str | None = Query(
            None, description="Optional timezone-aware knowledge cutoff"),
        scope: str = "personal",
        limit: int = Query(100, ge=1, le=200),
        cursor: int | None = Query(None, ge=0),
    ):
        return {"data": serialize(s07_service.recurring(
            scope=scope, as_of=as_of, knowledge_as_of=knowledge_as_of,
            limit=limit, cursor=cursor))}

    @app.post("/s07/recurring/{pattern_key}/state",
              response_model=S07RecurringStateResponse, responses=ERROR_RESPONSES)
    def s07_recurring_state(pattern_key: str, request: S07RecurringStateRequest):
        return {"data": serialize(s07_service.set_recurring_state(
            pattern_key, **request.model_dump()))}

    @app.get("/s07/reconciliation", response_model=S07ReconciliationResponse,
             responses=ERROR_RESPONSES)
    def s07_reconciliation(
        as_of: str = Query(..., description="Required timezone-aware economic cutoff"),
        scope: str = "personal", account_id: int | None = Query(None, ge=1),
        knowledge_as_of: str | None = Query(None),
        limit: int = Query(100, ge=1, le=200),
        cursor: int | None = Query(None, ge=0),
    ):
        return {"data": serialize(s07_service.reconciliation(
            scope=scope, account_id=account_id, as_of=as_of,
            knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor))}

    @app.post("/s07/reconciliation/{source_id}/confirm",
              response_model=S07ReconciliationConfirmResponse,
              responses=ERROR_RESPONSES)
    def s07_reconciliation_confirm(
        source_id: int, request: S07ReconciliationConfirmRequest,
    ):
        return {"data": serialize(s07_service.confirm_reconciliation(
            source_id, **request.model_dump()))}

    @app.get("/external-data/capabilities", response_model=S08CapabilitiesResponse,
             responses=ERROR_RESPONSES)
    def external_data_capabilities():
        return {"data": gateway.capabilities()}

    @app.get("/external-data/{family}", response_model=S08ExternalDataResponse,
             responses=ERROR_RESPONSES)
    def external_data(
        family: str,
        key: str = Query(..., min_length=1, max_length=256),
        economic_as_of: str = Query(..., description="Timezone-aware economic cutoff"),
        knowledge_as_of: str | None = Query(None, description="Optional timezone-aware knowledge cutoff"),
        limit: int = Query(100, ge=1, le=200),
        cursor: int = Query(0, ge=0),
    ):
        try:
            result = gateway.query(
                family=family, key=key, economic_as_of=economic_as_of,
                knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)
        except ValueError as exc:
            raise validation(str(exc)) from exc
        return {"data": serialize(result)}

    @app.get("/real-assets", response_model=S09RealAssetsResponse,
             responses=ERROR_RESPONSES)
    def real_assets(
        economic_as_of: str = Query(..., description="Economic cutoff, date or timezone-aware timestamp"),
        knowledge_as_of: str | None = Query(None, description="Optional knowledge cutoff"),
        scope: str = "personal", currency: str = "CNY",
        limit: int = Query(100, ge=1, le=200), cursor: int = Query(0, ge=0),
    ):
        try:
            result = s09_service.list_assets(
                scope=scope, economic_as_of=economic_as_of,
                knowledge_as_of=knowledge_as_of, currency=currency,
                limit=limit, cursor=cursor)
        except ValueError as exc:
            raise validation(str(exc)) from exc
        return {"data": serialize(result)}

    @app.get("/real-assets/{asset_id}/valuations",
             response_model=S09ValuationHistoryResponse, responses=ERROR_RESPONSES)
    def real_asset_valuations(
        asset_id: int,
        economic_as_of: str = Query(..., description="Economic cutoff, date or timezone-aware timestamp"),
        knowledge_as_of: str | None = Query(None, description="Optional knowledge cutoff"),
        scope: str = "personal", limit: int = Query(100, ge=1, le=200),
        cursor: int = Query(0, ge=0),
    ):
        try:
            result = s09_service.valuation_history(
                asset_id=asset_id, scope=scope, economic_as_of=economic_as_of,
                knowledge_as_of=knowledge_as_of, limit=limit, cursor=cursor)
        except LookupError as exc:
            raise not_found(str(exc)) from exc
        except ValueError as exc:
            raise validation(str(exc)) from exc
        return {"data": serialize(result)}

    generated_openapi = app.openapi

    def typed_openapi():
        schema = generated_openapi()
        # Retain the RC8 compatibility component for clients that cached its
        # name, while every actual route now references a concrete domain
        # response.  It is deliberately closed rather than an Any-map.
        schema.setdefault("components", {}).setdefault("schemas", {}).setdefault(
            "DataEnvelope", {
                "type": "object", "title": "DataEnvelope",
                "required": ["data"],
                "properties": {"data": {"type": "object", "additionalProperties": False}},
                "additionalProperties": False,
            })
        # The receive route accepts JSON and multipart forms through a single
        # security-validated parser; keep the JSON contract discoverable even
        # though the handler intentionally receives a raw Request.
        schema["components"]["schemas"].setdefault(
            "InboxReceiveFileRequest", InboxReceiveFileRequest.model_json_schema())
        return schema

    app.openapi = typed_openapi

    return app


def run_server(*, db: Database | None = None, host: str = DEFAULT_HOST,
               port: int = 8000, data_path: str | Path | None = None):
    """Run the local service; the default host is deliberately loopback only."""
    if host != DEFAULT_HOST:
        raise ValueError("S04 local service is loopback-only by default")
    import uvicorn
    main_app = create_app(db, data_path=data_path)
    receive_server = None
    receive_thread = None
    if os.getenv("PWOS_RECEIVE_HOST", "").strip():
        from src.api.receive_app import create_receive_app
        try:
            receive_port = int(os.getenv("PWOS_RECEIVE_PORT", "8011"))
        except ValueError as exc:
            raise ValueError("PWOS_RECEIVE_PORT must be an integer") from exc
        if receive_port < 1 or receive_port > 65535:
            raise ValueError("PWOS_RECEIVE_PORT must be between 1 and 65535")
        # This listener may bind to the LAN because it contains only the
        # receive page/state/upload surface; access logging is disabled so a
        # fragment-scoped pairing token can never be written to a URL log.
        receive_bind = os.getenv("PWOS_RECEIVE_BIND_HOST", "0.0.0.0").strip()
        receive_server = uvicorn.Server(uvicorn.Config(
            create_receive_app(main_app.state.service), host=receive_bind,
            port=receive_port, access_log=False, log_level="warning"))
        receive_thread = threading.Thread(
            target=receive_server.run, name="pwos-receive-only", daemon=True)
        receive_thread.start()
    try:
        uvicorn.run(main_app, host=host, port=port)
    finally:
        if receive_server is not None:
            receive_server.should_exit = True
        if receive_thread is not None:
            receive_thread.join(timeout=5)
