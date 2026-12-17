"""Independent read-only progress listener; no financial DB or job executor.

The existing authenticated business app issues access only AFTER checking the
actual job's actor/household. This listener shares the same enrolled IPC client;
it does not instantiate a second Engine, Store, ledger, or authentication DB.
"""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from src.api.native_operations import JobResponse, ProgressReceipt
from src.operations.contracts import Refused
from src.operations.progress_access import require_https_origin


class ProgressReceiptResponse(BaseModel):
    data: ProgressReceipt


def attach_progress_issuance(app, access):
    """Uses the parent's frozen authentication and CSRF middleware unchanged."""
    from src.api.native_operations import invoke
    from src.api.errors import unsupported
    from src.api.app import ERROR_RESPONSES

    @app.post('/admin/operations/jobs/{job_id}/progress-access', response_model=ProgressReceiptResponse,
              responses=ERROR_RESPONSES)
    def progress_access(request: Request, job_id: str):
        if access is None:
            raise unsupported('independent maintenance progress has not been enrolled')
        # invoke checks the current explicit grant AND asks the Agent to check
        # ownership of the admitted job. A guessed ID cannot mint a capability.
        invoke(request, 'job', job_id)
        actor, household = request.app.state.native_operations.authorized(request.state.identity)
        return {'data': access.issue(actor, household, job_id)}
    app.openapi_schema = None
    return app


def create_progress_app(service, access, *, allowed_origins):
    """No mutation routes, shell, root/Docker key, financial DB, or login store."""
    origins = tuple(allowed_origins)
    if not origins:
        raise Refused('OPERATIONS_PROGRESS_EXPLICIT_ORIGINS_REQUIRED')
    for origin in origins:
        require_https_origin(origin)
    app = FastAPI(title='PWOS maintenance progress (read only)', docs_url=None,
                  redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_methods=['GET'],
                       allow_headers=['Authorization'], allow_credentials=False, max_age=300)

    @app.middleware('http')
    async def private_response(request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.get('/operations/progress/{job_id}', response_model=JobResponse)
    def progress(request: Request, job_id: str):
        # No query tokens: browser/server access logs must never receive one.
        authorization = request.headers.get('authorization', '')
        if request.url.query or not authorization.startswith('Bearer '):
            return JSONResponse({'error': {'code': 'OPERATIONS_PROGRESS_ACCESS_DENIED'}}, status_code=401)
        try:
            identity = access.verify(authorization[7:], job_id)
            return {'data': service.job(identity, job_id)}
        except Refused:
            # Do not reveal a different household's existence or internal IPC.
            return JSONResponse({'error': {'code': 'OPERATIONS_PROGRESS_ACCESS_DENIED'}}, status_code=401)
    return app
