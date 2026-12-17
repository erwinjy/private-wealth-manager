"""Immutable model routing configuration; no default model, key or invented price."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import ipaddress
import re
from urllib.parse import urlsplit


def aware(value):
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.tzinfo is None:
        raise ValueError('Explicit timezone-aware timestamp required')
    return parsed.astimezone(timezone.utc).isoformat()


def exact(value):
    if isinstance(value, (float, bool)):
        raise ValueError('Decimal/string required; binary float forbidden')
    result = Decimal(value)
    if not result.is_finite() or result < 0:
        raise ValueError('Finite nonnegative Decimal required')
    return result


@dataclass(frozen=True)
class RateCard:
    version: str
    effective_at: str
    currency: str
    input_per_million: Decimal
    output_per_million: Decimal

    def __post_init__(self):
        if not self.version.strip() or not re.fullmatch('[A-Z]{3}', self.currency):
            raise ValueError('Rate card identity/currency required')
        aware(self.effective_at)
        exact(self.input_per_million)
        exact(self.output_per_million)

    def cost(self, input_units, output_units):
        return (exact(self.input_per_million) * input_units +
                exact(self.output_per_million) * output_units) / Decimal(1_000_000)


@dataclass(frozen=True)
class ModelConfig:
    key: str
    provider: str
    model: str
    endpoint: str
    enabled: bool = False
    cloud_allowed: bool = False
    secret_name: str | None = None
    allowed_hosts: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ('explain_summary',)
    output_limit: int = 512
    context_bytes: int = 16000
    timeout_seconds: int = 30
    rate_card: RateCard | None = None
    local_protocol: str = 'ollama'

    def __post_init__(self):
        if self.local_protocol not in {'ollama', 'openai-compatible'}:
            raise ValueError('Unsupported local model protocol')
        if type(self.enabled) is not bool or type(self.cloud_allowed) is not bool:
            raise ValueError('Explicit boolean permission flags required')
        if not isinstance(self.capabilities, tuple) or not isinstance(self.allowed_hosts, tuple):
            raise ValueError('Immutable capability/host tuples required')
        if any(type(value) is not int for value in (self.output_limit, self.context_bytes, self.timeout_seconds)):
            raise ValueError('Strict integer capacity/time limits required')
        if not re.fullmatch('[a-zA-Z0-9_.-]{1,64}', self.key):
            raise ValueError('Stable model key required')
        if self.provider not in {'local', 'openai', 'compatible'}:
            raise ValueError('Unsupported model protocol')
        if not 32 <= self.output_limit <= 4096 or not 256 <= self.context_bytes <= 64000:
            raise ValueError('Bounded context/output required')
        if not 1 <= self.timeout_seconds <= 60:
            raise ValueError('Bounded timeout required')
        if set(self.capabilities) - {'explain_summary', 'read_tools'}:
            raise ValueError('Unsupported capability; no accounting tools permitted')
        if self.secret_name and not re.fullmatch('[A-Z][A-Z0-9_]{1,63}', self.secret_name):
            raise ValueError('Secret reference required, never a credential')
        parsed = urlsplit(self.endpoint)
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Endpoint cannot contain credentials/query/fragment')
        if parsed.path not in {'', '/'}:
            raise ValueError('Configure endpoint origin only')
        if self.provider == 'local':
            try:
                loopback = ipaddress.ip_address(parsed.hostname or '').is_loopback
            except ValueError:
                loopback = False
            if parsed.scheme != 'http' or not loopback:
                raise ValueError('Local model requires numeric loopback HTTP')
        elif parsed.scheme != 'https' or parsed.hostname not in self.allowed_hosts:
            raise ValueError('Cloud requires explicit HTTPS host allowlist')
        if self.provider == 'openai' and parsed.hostname != 'api.openai.com':
            raise ValueError('OpenAI endpoint must be the official API origin')
        if self.model and (len(self.model) > 128 or not re.fullmatch('[a-zA-Z0-9_./:-]+', self.model)):
            raise ValueError('Invalid model identifier')

    @property
    def cloud(self):
        return self.provider != 'local'


class ModelRegistry:
    def __init__(self, models=(), *, default_key=None, task_routes=None):
        values = tuple(models)
        if len(values) > 32 or len({x.key for x in values}) != len(values):
            raise ValueError('Registry is bounded; duplicate model identity forbidden')
        self._models = {x.key: x for x in values}
        self.default_key = default_key
        self.task_routes = dict(task_routes or {})
        tasks = {'chat','analysis','coding','summarize','research','structured_output'}
        if set(self.task_routes) - tasks:
            raise ValueError('Unknown model-routing task')
        for keys in self.task_routes.values():
            if not isinstance(keys, (list, tuple)) or not 1 <= len(keys) <= 3 or len(set(keys)) != len(keys):
                raise ValueError('Task route requires one to three distinct model keys')
            if any(key not in self._models for key in keys):
                raise ValueError('Task route references unknown model')
        if default_key is not None and default_key not in self._models:
            raise ValueError('Default references unknown model')

    def route(self, task, *, selected_key=None, allow_fallback=False):
        if task not in {'chat','analysis','coding','summarize','research','structured_output'}:
            raise ValueError('Unknown task')
        configured = list(self.task_routes.get(task, []))
        keys = [selected_key] if selected_key else configured or ([self.default_key] if self.default_key else [])
        if selected_key and allow_fallback:
            keys += [key for key in configured if key != selected_key]
        if allow_fallback and len(keys) > 3:
            raise ValueError('Fallback route exceeds three-model bound')
        keys = keys if allow_fallback else keys[:1]
        if not keys or any(not self.get(key).enabled for key in keys):
            raise ValueError('No enabled task route/default; explicit configuration required')
        return keys

    def get(self, key):
        if key not in self._models:
            raise ValueError('Unknown configured model key')
        return self._models[key]

    def entries(self):
        return tuple(self._models.values())
