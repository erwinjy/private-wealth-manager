"""Fail-closed S06 NAS process entrypoint."""
from __future__ import annotations

import os
from pathlib import Path

from src.api.s06_app import create_s06_app
from src.infrastructure.s06.database import ServerDatabase


def build_app():
    url_file = os.getenv("PWOS_DATABASE_URL_FILE")
    if url_file:
        url = Path(url_file).read_text(encoding="utf-8").strip()
    else:
        url = os.environ["PWOS_DATABASE_URL"]
    storage = Path(os.environ.get("PWOS_STORAGE_ROOT", "/srv/pwos"))
    database = ServerDatabase(url, storage_root=storage, require_postgresql=True)
    origins = [value.strip() for value in os.environ["PWOS_ALLOWED_ORIGINS"].split(",")
               if value.strip()]
    return create_s06_app(database, database,
                          secret_root=os.environ.get("PWOS_SECRET_ROOT", "/run/secrets"),
                          allowed_origins=origins)


app = build_app()
