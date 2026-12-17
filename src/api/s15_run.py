"""Platform-neutral runtime factory; deployment profile supplies every path."""
import os
from pathlib import Path
from src.infrastructure.s06.database import ServerDatabase
from src.api.ob_app import create_ob_app
from src.api.s12_run import load_registry

def build_app():
    url=Path(os.environ['PWOS_DATABASE_URL_FILE']).read_text(encoding='utf-8').strip()
    db=ServerDatabase(url,storage_root=os.environ['PWOS_EVIDENCE_ROOT'],require_postgresql=True)
    if not db.readiness()['ready']:raise RuntimeError('Explicit schema migration required before runtime')
    app=create_ob_app(db,secret_root=os.environ['PWOS_SECRET_ROOT'],
        allowed_origins=[v.strip() for v in os.environ['PWOS_ALLOWED_ORIGINS'].split(',') if v.strip()],
        registry=load_registry(os.getenv('PWOS_AI_MODEL_CONFIG_FILE')))
    app.version=os.environ['PWOS_RELEASE_VERSION'];app.state.candidate=os.environ['PWOS_CANDIDATE']
    return app
