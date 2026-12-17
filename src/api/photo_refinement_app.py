"""Local crop checks and independent optional asset fields over exact RC18."""
from src.application.services.client_metadata import ClientMetadataService

VERSION='1.0.0-rc34.19-photo-refinement'
CANDIDATE='PrivateWealthManager-1.0-RC34.19-photo-refinement'

def build_app():
    from src.api.product_detail_app import build_app as parent
    app=parent()
    if app.state.candidate!='PrivateWealthManager-1.0-RC34.18-product-detail':
        raise RuntimeError('Exact RC34.18 parent required')
    manifest={**app.state.client_application_manifest,'candidate':CANDIDATE,
              'application_version':VERSION,'input_baseline':'RC34.18'}
    app.state.client_application_manifest=manifest
    app.state.client_metadata=ClientMetadataService(app.state.service.db,manifest)
    app.version=VERSION;app.state.candidate=CANDIDATE;app.openapi_schema=None
    return app
