"""S11 production ASGI entrypoint reusing the frozen S06 security boundary.

Run behind the existing VPN-only TLS proxy: uvicorn src.api.s11_run:app
--host 127.0.0.1. Production schema deployment remains Alembic, never create_all.
"""
import os
from pathlib import Path

from src.api.s11_app import create_s11_app
from src.infrastructure.s06.database import ServerDatabase


def build_app():
    url_file = os.getenv("PWOS_DATABASE_URL_FILE")
    url = Path(url_file).read_text(encoding="utf-8").strip() if url_file else os.environ["PWOS_DATABASE_URL"]
    db = ServerDatabase(url, storage_root=os.environ.get("PWOS_STORAGE_ROOT", "/srv/pwos"),
                        require_postgresql=True)
    if not db.readiness()["ready"]:
        raise RuntimeError("migrated PostgreSQL required before S11 startup")
    origins = [s.strip() for s in os.environ["PWOS_ALLOWED_ORIGINS"].split(",") if s.strip()]
    return create_s11_app(db, secret_root=os.environ.get("PWOS_SECRET_ROOT", "/run/secrets"),
                         allowed_origins=origins)


app = build_app()
