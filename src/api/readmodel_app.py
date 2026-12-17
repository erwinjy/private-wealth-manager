"""Version-bound RC34.11 read-model repair entry; reuse the authenticated app."""
from src.application.services.client_metadata import ClientMetadataService

CANDIDATE = 'PrivateWealthManager-1.0-RC34.11-readmodel-candidate'
VERSION = '1.0.0-rc34.11'


def attach_readmodel_release(app):
    if app.state.candidate != 'PrivateWealthManager-1.0-RC34.8-rd-nas-adapter':
        raise RuntimeError('EXACT_RC34_8_PARENT_APP_REQUIRED')
    manifest = {**app.state.client_application_manifest,
                'candidate': CANDIDATE, 'application_version': VERSION,
                'input_baseline': 'RC34.8-backend+RC34.10-static'}
    app.state.client_application_manifest = manifest
    app.state.client_metadata = ClientMetadataService(app.state.service.db, manifest)
    app.state.candidate = CANDIDATE
    app.version = VERSION
    app.openapi_schema = None
    return app


def build_app():
    from src.api.client_rd_transfer import build_app as parent_factory
    return attach_readmodel_release(parent_factory())
