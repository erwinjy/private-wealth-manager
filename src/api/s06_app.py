"""Authenticated S06 server surface wrapped around the frozen application core."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from src.api.app import create_app
from src.api.s10_app import attach_s10
from src.infrastructure.s06.auth import AuthService, AuthenticationError, RateLimitExceeded
from src.infrastructure.s06.observability import OperationalMetrics
from src.infrastructure.s06.outbox import Outbox
from src.infrastructure.s06.security import SECURITY_HEADERS
from src.infrastructure.s06.secrets import FileSecretStore
from src.api.password_login import PUBLIC_PASSWORD_PATHS, attach_password_login


S06_CANDIDATE = "PrivateWealthManager-1.0-RC17"
SAFE_PUBLIC_PATHS = {"/live", "/ready", "/version", "/auth/session",
                     "/auth/refresh", "/openapi.json"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class LoginRequest(BaseModel):
    device_id: str = Field(min_length=8, max_length=128)
    device_credential: str = Field(min_length=32, max_length=256)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=256)


def _load_s06_capabilities() -> dict:
    configured = os.getenv("PWOS_S06_CAPABILITY_MANIFEST")
    root = Path(__file__).resolve().parents[2]
    path = Path(configured).resolve() if configured else root / "S06_CAPABILITY_MANIFEST.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("RC17 capability manifest is unavailable") from exc
    if value.get("candidate") != S06_CANDIDATE:
        raise RuntimeError("RC17 capability manifest identity mismatch")
    return value


def _error(code: str, message: str, request_id: str, status: int):
    return JSONResponse(status_code=status, content={"error": {
        "code": code, "message": message, "details": {},
        "request_id": request_id,
    }})


def create_s06_app(core_db, ops_db, *, secret_root: str | Path,
                   allowed_origins: list[str]):
    if not allowed_origins or any(origin == "*" for origin in allowed_origins):
        raise ValueError("S06 requires explicit non-wildcard origins")
    secrets_store = FileSecretStore(secret_root)
    auth = AuthService(ops_db, secrets_store.read("session_signing_key"))
    metrics = OperationalMetrics()
    app = create_app(core_db)
    attach_s10(app, core_db)
    if core_db is not ops_db:
        raise ValueError("S06 financial writes and the transactional outbox must share one database")
    app.state.service.outbox = Outbox()
    app.title = "Private Wealth Manager Private Server"
    app.version = "1.0.0-rc17"
    app.state.candidate = S06_CANDIDATE
    app.state.auth = auth
    app.state.ops_db = ops_db
    app.state.metrics = metrics
    app.add_middleware(CORSMiddleware, allow_origins=allowed_origins,
                       allow_credentials=True, allow_methods=["GET", "POST"],
                       allow_headers=["Content-Type", "X-CSRF-Token",
                                      "X-Expected-Revision", "Idempotency-Key"])

    @app.middleware("http")
    async def security_boundary(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        request.state.request_id = request_id
        path = request.url.path
        identity = None
        scope_token = None
        origin = request.headers.get("Origin")
        phone_origin = path.startswith('/receive/') and origin in getattr(app.state, 'phone_receive_origins', ())
        if request.method in UNSAFE_METHODS and origin and origin not in allowed_origins and not phone_origin:
            return _error("ORIGIN_DENIED", "request origin is not allowed", request_id, 403)
        if path not in SAFE_PUBLIC_PATHS | PUBLIC_PASSWORD_PATHS and not path.startswith("/receive/"):
            token = request.cookies.get("pwos_session")
            if not token:
                return _error("AUTHENTICATION_REQUIRED", "authentication required",
                              request_id, 401)
            try:
                identity = auth.validate(token)
                request.state.identity = identity
                requested_scope = request.query_params.get("scope")
                if requested_scope and requested_scope not in {
                        "personal", identity["financial_scope"]}:
                    return _error("PERMISSION_DENIED", "resource is unavailable",
                                  request_id, 404)
                if request.method in UNSAFE_METHODS:
                    auth.verify_csrf(identity, request.headers.get("X-CSRF-Token", ""))
                    expected = request.headers.get("X-Expected-Revision")
                    if path.startswith("/corrections/") and expected != str(identity["revision"]):
                        return _error("REVISION_CONFLICT", "server revision changed",
                                      request_id, 409)
            except AuthenticationError as exc:
                metrics.increment("session_failures_total")
                return _error(exc.code, str(exc), request_id, 401)
            scope_token = app.state.service.bind_authorized_scope(
                identity["financial_scope"])
        try:
            response = await call_next(request)
        finally:
            if scope_token is not None:
                app.state.service.reset_authorized_scope(scope_token)
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        if request.url.scheme == "https" or os.getenv("PWOS_HTTPS_BOUNDARY") == "1":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        metrics.increment("api_requests_total")
        return response

    # Replace public operational routes without mutating frozen financial handlers.
    app.router.routes = [route for route in app.router.routes
                         if getattr(route, "path", None) not in
                         {"/health", "/version", "/capabilities"}]

    @app.get("/live")
    def live():
        return {"data": {"live": True, "candidate": S06_CANDIDATE}}

    @app.get("/ready")
    def ready():
        state = ops_db.readiness()
        return JSONResponse(status_code=200 if state.get("ready") else 503,
                            content={"data": state})

    @app.get("/version")
    def version():
        return {"data": {"candidate": S06_CANDIDATE, "core_baseline": "RC7",
                         "input_baseline": "RC16", "core_schema": 14,
                         "infrastructure_revision": ops_db.INFRASTRUCTURE_REVISION}}

    @app.get("/capabilities")
    def capabilities():
        return {"data": _load_s06_capabilities()}

    @app.post("/auth/session")
    def login(payload: LoginRequest, request: Request):
        source = request.client.host if request.client else "unknown"
        try:
            tokens = auth.login(device_id=payload.device_id,
                                device_credential=payload.device_credential,
                                source_fingerprint=source)
        except RateLimitExceeded as exc:
            return _error(exc.code, str(exc), request.state.request_id, 429)
        except AuthenticationError as exc:
            return _error(exc.code, str(exc), request.state.request_id, 401)
        response = JSONResponse({"data": {
            "session_id": tokens.session_id, "refresh_token": tokens.refresh_token,
            "csrf_token": tokens.csrf_token, "expires_at": tokens.expires_at,
        }})
        response.set_cookie("pwos_session", tokens.access_token, httponly=True,
                            secure=True, samesite="strict", path="/")
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/auth/refresh")
    def refresh(payload: RefreshRequest, request: Request):
        try:
            tokens = auth.rotate_refresh(payload.refresh_token)
        except AuthenticationError as exc:
            return _error(exc.code, str(exc), request.state.request_id, 401)
        response = JSONResponse({"data": {
            "session_id": tokens.session_id, "refresh_token": tokens.refresh_token,
            "csrf_token": tokens.csrf_token, "expires_at": tokens.expires_at,
        }})
        response.set_cookie("pwos_session", tokens.access_token, httponly=True,
                            secure=True, samesite="strict", path="/")
        return response

    @app.post("/auth/logout")
    def logout(request: Request):
        auth.logout(request.state.identity["session_id"])
        response = JSONResponse({"data": {"status": "REVOKED"}})
        response.delete_cookie("pwos_session", path="/")
        return response

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics_endpoint():
        return metrics.render_prometheus()

    attach_password_login(app, auth, allowed_origins)
    return app
