"""Receive usability release over the exact RC34.14 application factory."""
from src.application.services.client_metadata import ClientMetadataService

VERSION = '1.0.0-rc34.15-phone-batch'
CANDIDATE = 'PrivateWealthManager-1.0-RC34.15-phone-batch'


def attach_receive_repair(app):
    if app.state.candidate != 'PrivateWealthManager-1.0-RC34.14-delivery-repair':
        raise RuntimeError('Exact RC34.14 parent required')
    manifest = {**app.state.client_application_manifest, 'candidate': CANDIDATE,
                'application_version': VERSION, 'input_baseline': 'RC34.14'}
    app.state.client_application_manifest = manifest
    app.state.client_metadata = ClientMetadataService(app.state.service.db, manifest)
    app.version = VERSION
    app.state.candidate = CANDIDATE
    app.openapi_schema = None
    return app


def build_app():
    from src.api.delivery_app import build_app as parent
    return attach_receive_repair(parent())
