"""Platform confirmation and offline import release over the exact RC16 parent."""
from contextlib import asynccontextmanager
from src.application.services.client_metadata import ClientMetadataService
from src.api.automatic_imports import attach_automatic_imports

VERSION='1.0.0-rc34.17-platform-import'
CANDIDATE='PrivateWealthManager-1.0-RC34.17-platform-import'

def attach_platform_imports(app,*,parser=None):
    if app.state.candidate!='PrivateWealthManager-1.0-RC34.16-ai-settings':
        raise RuntimeError('Exact RC34.16 parent required')
    attach_automatic_imports(app,parser=parser)
    manifest={**app.state.client_application_manifest,'candidate':CANDIDATE,
              'application_version':VERSION,'input_baseline':'RC34.16'}
    app.state.client_application_manifest=manifest
    app.state.client_metadata=ClientMetadataService(app.state.service.db,manifest)
    app.version=VERSION;app.state.candidate=CANDIDATE
    previous=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(instance):
        async with previous(instance) as state:
            instance.state.automatic_imports.start()
            try:yield state
            finally:instance.state.automatic_imports.close()
    app.router.lifespan_context=lifespan
    app.openapi_schema=None
    return app

def build_app():
    from src.api.ai_settings_app import build_app as parent
    return attach_platform_imports(parent())
