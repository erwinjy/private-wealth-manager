"""AI connection usability release over the exact phone batch factory."""
from src.application.services.client_metadata import ClientMetadataService

VERSION = '1.0.0-rc34.16-ai-settings'
CANDIDATE = 'PrivateWealthManager-1.0-RC34.16-ai-settings'


def attach_ai_settings(app):
    if app.state.candidate != 'PrivateWealthManager-1.0-RC34.15-phone-batch':
        raise RuntimeError('Exact RC34.15 parent required')
    manifest = {**app.state.client_application_manifest, 'candidate': CANDIDATE,
                'application_version': VERSION, 'input_baseline': 'RC34.15'}
    app.state.client_application_manifest = manifest
    app.state.client_metadata = ClientMetadataService(app.state.service.db, manifest)
    app.version = VERSION
    app.state.candidate = CANDIDATE
    app.openapi_schema = None
    return app


def build_app():
    from src.api.receive_repair_app import build_app as parent
    return attach_ai_settings(parent())
