"""Opt-in S10 local application extension; frozen S04 route inventory persists."""
from __future__ import annotations

from src.api.app import ERROR_RESPONSES, create_app
from src.api.s10_routes import router
from src.application.services.s10_services import S10ApplicationService


def attach_s10(app, db):
    service = S10ApplicationService(db)
    service.require_operational_schema()
    app.state.s10_service = service
    app.include_router(router, responses=ERROR_RESPONSES)
    return app


def create_s10_app(db):
    return attach_s10(create_app(db), db)
