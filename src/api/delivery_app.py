"""RC34.14 usability successor; retain the enrolled application factory."""
from src.api.phone_receive_runtime import attach_phone_receive
from src.application.services.client_metadata import ClientMetadataService

VERSION = '1.0.0-rc34.14-delivery-repair'
CANDIDATE = 'PrivateWealthManager-1.0-RC34.14-delivery-repair'


def attach_delivery(app):
    if app.state.candidate != 'PrivateWealthManager-1.0-RC34.13-ai-connections':
        raise RuntimeError('Exact RC34.13 parent required')
    attach_phone_receive(app)
    manifest = {**app.state.client_application_manifest, 'candidate':CANDIDATE,
                'application_version':VERSION, 'input_baseline':'RC34.13+Operations79'}
    app.state.client_application_manifest = manifest
    app.state.client_metadata = ClientMetadataService(app.state.service.db, manifest)
    app.version = VERSION
    app.state.candidate = CANDIDATE
    app.openapi_schema = None
    return app


def build_app():
    from src.api.native_operations_app import build_app as parent
    return attach_delivery(parent())
