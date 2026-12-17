"""Connection setup for the existing registry; no inference or accounting writes.

Local discovery retains the loopback-only contract (including an enrolled LAN
relay). Cloud directory probes pin a public DNS result and verify TLS with SNI;
redirects, proxy environment and private/link-local destinations are refused.
"""
from decimal import Decimal
import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
from urllib.parse import urlsplit

from .adapters import strict_json
from .contracts import ModelConfig, RateCard
from .discovery import LocalProvider, discover, model_key
from .failures import ProviderHTTPFailure

MAX_DIRECTORY = 1024 * 1024


def normalized_origin(endpoint):
    p = urlsplit(endpoint)
    if (p.path not in {'', '/', '/v1', '/v1/'} or p.username or p.password or
            p.query or p.fragment or not p.hostname or
            any(c.isspace() or ord(c) < 32 for c in endpoint)):
        raise ValueError('Use an origin or /v1 base URL without credentials')
    # Reading port also rejects malformed and out-of-range port values.
    _ = p.port
    return p._replace(path='', query='', fragment='').geturl().rstrip('/')


def public_addresses(host, port, *, resolver=socket.getaddrinfo):
    if not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', host) or host.endswith('.'):
        raise ValueError('Public HTTPS hostname required')
    rows = resolver(host, port, type=socket.SOCK_STREAM)
    addresses = sorted({row[4][0] for row in rows})
    if not addresses or len(addresses) > 16:
        raise ValueError('Bounded public DNS results required')
    if any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError('Private, loopback, reserved and link-local cloud destinations refused')
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection((self.address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def cloud_request(origin, path, *, credential, body=None, timeout=5, limit=MAX_DIRECTORY):
    p = urlsplit(origin)
    if p.scheme != 'https' or p.path not in {'', '/'} or p.username or p.password or p.query or p.fragment:
        raise ValueError('Public HTTPS origin required')
    addresses = public_addresses(p.hostname or '', p.port or 443)
    if path not in {'/v1/models', '/v1/responses', '/v1/chat/completions'}:
        raise ValueError('Unsupported cloud API path')
    connection = PinnedHTTPS(p.hostname, p.port or 443, addresses[0], timeout)
    try:
        import json
        headers = {'Accept': 'application/json', 'Content-Type': 'application/json'}
        if credential:
            headers['Authorization'] = 'Bearer ' + credential
        connection.request('GET' if body is None else 'POST', path,
            body=None if body is None else json.dumps(body, allow_nan=False).encode(), headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ProviderHTTPFailure(response.status)
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('Directory exceeds limit')
        return strict_json(raw)
    finally:
        connection.close()


def cloud_directory(origin, credential):
    return cloud_request(origin, '/v1/models', credential=credential)


def connection_config(body, *, secret_name=None):
    endpoint = normalized_origin(body['endpoint'])
    provider = body['provider']
    model = body.get('model') or ''
    protocol = body.get('local_protocol', 'ollama')
    if provider == 'local':
        p = LocalProvider('connection', 'ollama' if protocol == 'ollama' else 'openai-compatible', endpoint)
        key = model_key(p, model)
    else:
        host = urlsplit(endpoint).hostname or ''
        # Validate destination class without contacting DNS during a config write.
        # The actual transport pins and checks DNS before any credential is sent.
        if host.lower() in {'localhost', 'localhost.localdomain'} or host.lower().endswith(('.local', '.localhost', '.internal')):
            raise ValueError('Local endpoints must use the existing local relay')
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', host):
                raise ValueError('Valid public hostname required') from None
        else:
            if not address.is_global:
                raise ValueError('Non-public cloud address refused')
        key = 'api.' + hashlib.sha256((provider + '\0' + endpoint + '\0' + model).encode()).hexdigest()[:40]
    rate = body.get('rate_card')
    if rate is not None:
        rate = dict(rate)
        for name in ('input_per_million', 'output_per_million'):
            if not isinstance(rate[name], str):
                raise ValueError('Rate must be a Decimal string')
            rate[name] = Decimal(rate[name])
        rate = RateCard(**rate)
    config = ModelConfig(key=key, provider=provider, model=model, endpoint=endpoint,
        enabled=body.get('enabled', False), cloud_allowed=body.get('cloud_allowed', False),
        secret_name=secret_name, allowed_hosts=(() if provider == 'local' else (urlsplit(endpoint).hostname,)),
        local_protocol=protocol, rate_card=rate,
        output_limit=body.get('output_limit', 512), context_bytes=body.get('context_bytes', 16000),
        timeout_seconds=body.get('timeout_seconds', 30),
        capabilities=tuple(body.get('capabilities', ('explain_summary',))))
    if not model:
        raise ValueError('Explicit model identifier required')
    if config.cloud and config.enabled and not (config.cloud_allowed and config.rate_card):
        raise ValueError('Enabling cloud requires explicit consent and a versioned price card')
    return config


def probe_connection(body, *, credential=None):
    """No model loading/inference, billable generation or financial context."""
    config = connection_config({**body, 'enabled': False})
    if not config.cloud:
        p = LocalProvider('connection', 'ollama' if config.local_protocol == 'ollama' else 'openai-compatible', config.endpoint)
        observed = discover([p])[0]
        models = [m['model'] for m in observed['models']]
        return {'status': observed['status'], 'reason': observed['reason'], 'models': models,
                'selected_model_available': config.model in models, 'inference_verified': False, 'financial_writes': 0}
    if not credential:
        return {'status': 'NOT_CONFIGURED', 'reason': 'CREDENTIAL_REQUIRED', 'models': [],
                'selected_model_available': False, 'inference_verified': False, 'financial_writes': 0}
    try:
        value = cloud_directory(config.endpoint, credential)
        rows = value.get('data') if isinstance(value, dict) else None
        if not isinstance(rows, list) or len(rows) > 2048:
            raise ValueError('Invalid directory')
        names = []
        for row in rows:
            name = row.get('id') if isinstance(row, dict) else None
            if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9_./:-]{1,128}', name) or name in names:
                raise ValueError('Invalid model identifier')
            names.append(name)
        return {'status': 'ONLINE', 'reason': 'DIRECTORY_VERIFIED_NOT_INFERENCE', 'models': names,
                'selected_model_available': config.model in names, 'inference_verified': False, 'financial_writes': 0}
    except Exception:
        return {'status': 'UNAVAILABLE', 'reason': 'DIRECTORY_OR_AUTH_CHECK_FAILED', 'models': [],
                'selected_model_available': False, 'inference_verified': False, 'financial_writes': 0}
