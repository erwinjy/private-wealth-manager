"""Finite public failure codes; never expose provider bodies or exception text."""
from urllib.error import HTTPError, URLError

FAILURE_CODES = frozenset({
    'PROVIDER_TIMEOUT', 'PROVIDER_AUTH_REJECTED', 'PROVIDER_RATE_LIMIT',
    'PROVIDER_HTTP_FAILURE', 'PROVIDER_UNREACHABLE', 'INVALID_MODEL_RESPONSE',
    'OUTPUT_LIMIT_REACHED', 'MODEL_IDENTITY_MISMATCH', 'TRANSPORT_OR_PROTOCOL_FAILURE',
})


class ProviderHTTPFailure(Exception):
    def __init__(self, status):
        self.status = status


class ProviderProtocolFailure(ValueError):
    def __init__(self, code):
        self.code = code if code in FAILURE_CODES else 'INVALID_MODEL_RESPONSE'


def failure_code(error):
    if isinstance(error, ProviderProtocolFailure):
        return error.code
    if isinstance(error, (HTTPError, ProviderHTTPFailure)):
        status = error.code if isinstance(error, HTTPError) else error.status
        return ('PROVIDER_AUTH_REJECTED' if status in {401, 403} else
                'PROVIDER_RATE_LIMIT' if status == 429 else 'PROVIDER_HTTP_FAILURE')
    if isinstance(error, TimeoutError) or (isinstance(error, URLError) and
                                          isinstance(error.reason, TimeoutError)):
        return 'PROVIDER_TIMEOUT'
    if isinstance(error, (OSError, URLError)):
        return 'PROVIDER_UNREACHABLE'
    if isinstance(error, (ValueError, KeyError, TypeError)):
        return 'INVALID_MODEL_RESPONSE'
    return 'TRANSPORT_OR_PROTOCOL_FAILURE'
