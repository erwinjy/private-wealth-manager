"""Product asset detail recognition over the exact RC17 application."""
from src.application.services.client_metadata import ClientMetadataService

VERSION = '1.0.0-rc34.18-product-detail'
CANDIDATE = 'PrivateWealthManager-1.0-RC34.18-product-detail'


def build_app():
    from src.api.platform_import_app import build_app as parent
    app = parent()
    if app.state.candidate != 'PrivateWealthManager-1.0-RC34.17-platform-import':
        raise RuntimeError('Exact RC34.17 parent required')
    manifest = {**app.state.client_application_manifest, 'candidate': CANDIDATE,
                'application_version': VERSION, 'input_baseline': 'RC34.17'}
    app.state.client_application_manifest = manifest
    app.state.client_metadata = ClientMetadataService(app.state.service.db, manifest)
    app.version = VERSION
    app.state.candidate = CANDIDATE
    app.openapi_schema = None
    return app
