"""Username login/enrollment and reload recovery on the existing S06 authority."""
from typing import Literal
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from src.infrastructure.s06.auth import AuthenticationError, RateLimitExceeded
from src.infrastructure.s06.password_auth import PasswordAuthService, username_key, password_bytes


PUBLIC_PASSWORD_PATHS = {'/auth/password/login', '/auth/password/enroll', '/auth/resume'}


class PasswordLoginRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=3, max_length=64)
    password: SecretStr

    @field_validator('username')
    @classmethod
    def valid_username(cls, value):
        username_key(value)
        return value

    @field_validator('password')
    @classmethod
    def valid_password(cls, value):
        password_bytes(value.get_secret_value())
        return value


class PasswordEnrollmentRequest(PasswordLoginRequest):
    device_id: str = Field(min_length=8, max_length=128)
    device_credential: SecretStr = Field(min_length=32, max_length=256)
    explicit_confirmation: Literal[True]


class SessionData(BaseModel):
    session_id: str
    refresh_token: str
    csrf_token: str
    expires_at: str


class SessionResponse(BaseModel):
    data: SessionData


class AuthErrorData(BaseModel):
    code: Literal['AUTHENTICATION_REQUIRED', 'ORIGIN_DENIED', 'RATE_LIMITED', 'VALIDATION_ERROR', 'INTERNAL_ERROR']
    message: str
    details: dict
    request_id: str | None = None


class AuthErrorResponse(BaseModel):
    error: AuthErrorData


ERRORS = {status: {'model': AuthErrorResponse} for status in (401, 403, 422, 429, 500)}


def attach_password_login(app, auth, allowed_origins):
    service = PasswordAuthService(auth)
    app.state.password_auth = service

    def error(request, code, status):
        return JSONResponse(status_code=status, content={'error': {
            'code': code, 'message': '认证未通过，请核对输入或稍后重试。',
            'details': {}, 'request_id': request.state.request_id}})

    def boundary(request):
        # Mandatory Origin (not optional) + non-simple header: login CSRF and
        # cross-site cookie/token extraction are rejected before any writes.
        return request.headers.get('Origin') in allowed_origins and request.headers.get('X-PWOS-Session') == '1'

    def response(tokens):
        result = JSONResponse({'data': {'session_id': tokens.session_id,
            'refresh_token': tokens.refresh_token, 'csrf_token': tokens.csrf_token,
            'expires_at': tokens.expires_at}})
        result.set_cookie('pwos_session', tokens.access_token, httponly=True,
                          secure=True, samesite='strict', path='/')
        result.headers['Cache-Control'] = 'no-store'
        return result

    def execute(request, function, **kwargs):
        if not boundary(request):
            return error(request, 'ORIGIN_DENIED', 403)
        try:
            return response(function(**kwargs))
        except RateLimitExceeded:
            return error(request, 'RATE_LIMITED', 429)
        except AuthenticationError:
            return error(request, 'AUTHENTICATION_REQUIRED', 401)

    @app.post('/auth/password/login', response_model=SessionResponse, responses=ERRORS)
    def login(payload: PasswordLoginRequest, request: Request):
        return execute(request, service.login, username=payload.username,
            password=payload.password.get_secret_value(), source=request.client.host if request.client else 'unknown')

    @app.post('/auth/password/enroll', response_model=SessionResponse, responses=ERRORS)
    def enroll(payload: PasswordEnrollmentRequest, request: Request):
        return execute(request, service.enroll, username=payload.username,
            password=payload.password.get_secret_value(), device_id=payload.device_id,
            device_credential=payload.device_credential.get_secret_value(),
            source=request.client.host if request.client else 'unknown')

    @app.post('/auth/resume', response_model=SessionResponse, responses=ERRORS)
    def resume(request: Request):
        return execute(request, service.resume, access_token=request.cookies.get('pwos_session', ''))
