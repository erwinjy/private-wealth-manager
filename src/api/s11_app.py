"""Opt-in authenticated S11 application surface over the frozen S06/S10 core."""
from __future__ import annotations

from src.api.app import ERROR_RESPONSES
from src.api.s06_app import create_s06_app
from src.api.s11_routes import router
from src.application.services.s11_services import S11ApplicationService
from src.investment.evidence import S11EvidenceService


def create_s11_app(db, *, secret_root, allowed_origins, external_gateway=None):
    app = create_s06_app(db, db, secret_root=secret_root,
                         allowed_origins=allowed_origins)
    app.state.s11_service = S11ApplicationService(db, external_gateway=external_gateway)
    app.state.s11_evidence = S11EvidenceService(db)
    app.title = "Private Wealth Manager S11 Analytical Application"
    app.version = "1.0.0-rc27"
    app.state.candidate = "PrivateWealthManager-1.0-RC27"
    app.include_router(router, responses=ERROR_RESPONSES)
    return app
