"""Upload-only LAN surface for an S05 short-lived receive capability.

This application intentionally has no financial read routes.  It shares an
``S04ApplicationService`` instance with the loopback application so a session
created on the desktop can be consumed by a phone without exposing accounts,
ledger, corrections, or Financial Truth to the LAN.
"""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse

from src.api.errors import ApiServiceError, validation
from src.api.schemas import InboxReceiveFileRequest
from src.api.serialization import serialize
from src.application.services.s04_services import S04ApplicationService


PHONE_PAGE = Path(__file__).resolve().parents[1] / "ui" / "mobile_receive_s05.html"


def _error_body(exc: ApiServiceError) -> dict:
    return {"error": {"code": exc.code, "message": exc.message,
                      "details": serialize(exc.details)}}


def create_receive_app(service: S04ApplicationService) -> FastAPI:
    """Create a route-isolated receive-only application."""
    app = FastAPI(
        title="Private Wealth Manager Receive-Only Bridge",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.service = service
    app.state.surface = "S05_RECEIVE_ONLY"

    @app.middleware("http")
    async def receive_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(ApiServiceError)
    async def service_error(_: Request, exc: ApiServiceError):
        return JSONResponse(status_code=exc.status_code, content=_error_body(exc))

    @app.get("/receive/{session_id}", response_class=HTMLResponse)
    def receive_page(session_id: str):
        # Existence/status validation is safe and does not reveal financial data.
        service.receive_session_status(session_id)
        return HTMLResponse(PHONE_PAGE.read_text(encoding="utf-8"))

    @app.get("/receive/{session_id}/state")
    def receive_state(
        session_id: str,
        receive_token: Annotated[str | None, Header(alias="X-Receive-Token")] = None,
    ):
        if not receive_token:
            raise validation("X-Receive-Token is required")
        return {"data": serialize(service.receive_session_status(session_id, receive_token))}

    @app.post("/receive/{session_id}/files")
    async def receive_file(
        session_id: str,
        request: Request,
        receive_token: Annotated[str | None, Header(alias="X-Receive-Token")] = None,
    ):
        if not receive_token:
            raise validation("X-Receive-Token is required")
        # Validate the capability before parsing or buffering file content.
        service._receive_session(session_id, receive_token)
        try:
            maximum = 30 * 1024 * 1024 + 65536
            content = bytearray()
            async for chunk in request.stream():
                if len(content) + len(chunk) > maximum:
                    raise validation('file exceeds the 30 MB receive limit')
                content.extend(chunk)
            request._body = bytes(content)
            form = await request.form(max_files=1, max_fields=0)
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise validation("multipart field 'file' is required")
            raw = await upload.read()
            payload = InboxReceiveFileRequest(
                filename=getattr(upload, "filename", "upload.bin"),
                mime_type=getattr(upload, "content_type", None) or "application/octet-stream",
                content_base64=base64.b64encode(raw).decode("ascii"),
            )
        except ApiServiceError:
            raise
        except Exception as exc:
            raise validation("invalid receive file payload") from exc
        return {"data": {"item": serialize(service.receive_inbox_file(
            session_id, receive_token, filename=payload.filename,
            mime_type=payload.mime_type, content_base64=payload.content_base64))}}

    return app

