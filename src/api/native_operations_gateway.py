"""Unprivileged control-plane composition, independent of the business app.

Reuses the existing S06 authentication service, explicit user/household grants,
operations routes, and enrolled Agent client. No login/password store, financial
app factory, ledger, root key, Docker API, queue, or worker is created here.
Deployment must supply an auth-table-only PostgreSQL connection and retain this
listener when the four business containers enter maintenance.
"""
from uuid import uuid4
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from anyio import CapacityLimiter,to_thread
from src.api.app import _error_body
from src.api.errors import ApiServiceError
from src.api.native_operations import attach_native_operations
from src.api.native_operations_progress import create_progress_app
from src.infrastructure.s06.auth import AuthService, AuthenticationError
from src.infrastructure.s06.security import SECURITY_HEADERS
from src.operations.contracts import Refused
from src.operations.progress_access import require_https_origin


def create_operations_gateway(*, auth, client, admin_grants, progress_access,
                              allowed_origins, current_version):
    if not isinstance(auth, AuthService):
        raise Refused('EXISTING_AUTH_SERVICE_REQUIRED')
    if client is None or not admin_grants or progress_access is None:
        raise Refused('OPERATIONS_GATEWAY_EXPLICIT_ENROLLMENT_REQUIRED')
    origins = tuple(allowed_origins)
    if not origins:
        raise Refused('OPERATIONS_PROGRESS_EXPLICIT_ORIGINS_REQUIRED')
    for origin in origins:
        require_https_origin(origin)
    app = FastAPI(title='PWOS NAS operations gateway', version=current_version,
                  docs_url=None, redoc_url=None, openapi_url=None)
    attach_native_operations(app, client=client, admin_grants=admin_grants, progress_access=progress_access)
    progress = create_progress_app(app.state.native_operations, progress_access, allowed_origins=origins)
    # Reuse its one read-only route without another worker/store or overlapping
    # mutation endpoints. The outer gateway handles all response security/CORS.
    app.router.routes.extend(progress.router.routes)
    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_credentials=True,
                       allow_methods=['GET','POST'], allow_headers=['Content-Type','X-CSRF-Token','Authorization'])
    # A separate bounded auth admission limit leaves the ordinary endpoint
    # worker capacity available for read-only progress during database outages.
    auth_limiter=CapacityLimiter(4)

    def denied(code, status):
        return JSONResponse({'error':{'code':code,'message':'operations request unavailable','details':{}}},
                            status_code=status,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})

    @app.middleware('http')
    async def boundary(request, call_next):
        request.state.request_id = str(uuid4())
        # CORS preflight carries no authority; CORS middleware validates it.
        if request.method != 'OPTIONS' and not request.url.path.startswith('/operations/progress/'):
            origin = request.headers.get('origin')
            if request.method not in ('GET','HEAD') and origin and origin not in origins:
                return denied('ORIGIN_DENIED',403)
            token = request.cookies.get('pwos_session')
            if not token:
                return denied('AUTHENTICATION_REQUIRED',401)
            try:
                # Existing synchronous auth can wait on PostgreSQL maintenance.
                # Keep the listener loop available for previously admitted jobs.
                request.state.identity = await to_thread.run_sync(auth.validate,token,limiter=auth_limiter)
                if request.method not in ('GET','HEAD'):
                    auth.verify_csrf(request.state.identity,request.headers.get('X-CSRF-Token',''))
            except AuthenticationError:
                return denied('AUTHENTICATION_REQUIRED',401)
            except Exception:
                # Database unavailability does not create an authenticated user.
                # A previously admitted read-only progress ticket remains usable.
                return denied('OPERATIONS_AUTHENTICATION_UNAVAILABLE',503)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Request-ID'] = request.state.request_id
        response.headers['Referrer-Policy'] = 'no-referrer'
        for name,value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.exception_handler(ApiServiceError)
    async def api_error(_, error):
        return JSONResponse(_error_body(error.code,error.message,error.details),status_code=error.status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_, error):
        # Do not echo submitted commands, tokens, passwords or input values.
        return JSONResponse(_error_body('VALIDATION_ERROR','request validation failed'),status_code=422)

    @app.exception_handler(Exception)
    async def internal_error(_, error):
        return JSONResponse(_error_body('INTERNAL_ERROR','operations gateway unavailable'),status_code=500)

    return app
