"""Optional S13 server factory, inherits S06 PostgreSQL/VPN/secrets boundary."""
import os
from pathlib import Path
from src.infrastructure.s06.database import ServerDatabase
from src.api.s12_run import load_registry
from src.api.s13_app import create_s13_app

def build_app():
    file=os.getenv('PWOS_DATABASE_URL_FILE')
    url=Path(file).read_text(encoding='utf-8').strip() if file else os.environ['PWOS_DATABASE_URL']
    db=ServerDatabase(url,storage_root=os.environ.get('PWOS_STORAGE_ROOT','/srv/pwos'),require_postgresql=True)
    if not db.readiness()['ready']:raise RuntimeError('Migrated PostgreSQL required')
    origins=[v.strip() for v in os.environ['PWOS_ALLOWED_ORIGINS'].split(',') if v.strip()]
    return create_s13_app(db,secret_root=os.environ.get('PWOS_SECRET_ROOT','/run/secrets'),allowed_origins=origins,
                         registry=load_registry(os.getenv('PWOS_AI_MODEL_CONFIG_FILE')))

# uvicorn src.api.s13_run:build_app --factory --host 127.0.0.1
