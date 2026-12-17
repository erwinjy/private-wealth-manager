"""Opt-in S12 production entry; existing S06 VPN/TLS boundary remains mandatory."""
import os
from pathlib import Path
from decimal import Decimal
from src.api.s12_app import create_s12_app
from src.ai_gateway.adapters import strict_json
from src.ai_gateway.contracts import ModelConfig, ModelRegistry, RateCard
from src.infrastructure.s06.database import ServerDatabase


def load_registry(path=None):
    if path is None:
        return ModelRegistry()
    path = Path(path)
    if path.stat().st_size > 64000:
        raise ValueError('Model registry exceeds size bound')
    data = strict_json(path.read_bytes())
    if not isinstance(data, dict) or 'models' not in data or set(data) - {'models','routing'} or not isinstance(data['models'], list):
        raise ValueError('Explicit models configuration required')
    models = []
    for value in data['models']:
        if not isinstance(value, dict):
            raise ValueError('Invalid model entry')
        value = dict(value)
        for flag in ('enabled', 'cloud_allowed'):
            if flag in value and type(value[flag]) is not bool:
                raise ValueError('Explicit boolean enablement required')
        if value.get('rate_card') is not None:
            rate = dict(value['rate_card'])
            for key in ('input_per_million', 'output_per_million'):
                if not isinstance(rate[key], str):
                    raise ValueError('Rate money must be a decimal string')
                rate[key] = Decimal(rate[key])
            value['rate_card'] = RateCard(**rate)
        for key in ('allowed_hosts', 'capabilities'):
            if key in value:
                if not isinstance(value[key], list):
                    raise ValueError('Configuration list required')
                value[key] = tuple(value[key])
        models.append(ModelConfig(**value))
    routing = data.get('routing', {})
    if not isinstance(routing, dict) or set(routing) - {'default_key','tasks'}:
        raise ValueError('Invalid explicit routing configuration')
    return ModelRegistry(models, default_key=routing.get('default_key'), task_routes=routing.get('tasks'))


def build_app():
    url_file = os.getenv('PWOS_DATABASE_URL_FILE')
    url = Path(url_file).read_text(encoding='utf-8').strip() if url_file else os.environ['PWOS_DATABASE_URL']
    db = ServerDatabase(url, storage_root=os.environ.get('PWOS_STORAGE_ROOT', '/srv/pwos'), require_postgresql=True)
    if not db.readiness()['ready']:
        raise RuntimeError('Migrated PostgreSQL required before S12 startup')
    origins = [s.strip() for s in os.environ['PWOS_ALLOWED_ORIGINS'].split(',') if s.strip()]
    return create_s12_app(db, secret_root=os.environ.get('PWOS_SECRET_ROOT', '/run/secrets'),
                         allowed_origins=origins, registry=load_registry(os.getenv('PWOS_AI_MODEL_CONFIG_FILE')))


# Uvicorn factory entry avoids starting a DB merely by importing the config loader:
# uvicorn src.api.s12_run:build_app --factory --host 127.0.0.1
