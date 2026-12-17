"""Deployment-only loopback transport to one operator-authorized PC Ollama.

No model registry, accounting code, DB access, download endpoints or cloud fallback.
The LAN endpoint is deliberately fixed, not derived from request headers or URLs.
"""
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

TARGET = 'http://ollama-host.example.invalid:11434'
BIND = ('127.0.0.1', 11434)
MAX_REQUEST = 64000
MAX_RESPONSE = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def strict_json(raw):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError('Duplicate field')
            out[key] = value
        return out
    def nonfinite(value):
        raise ValueError('Nonfinite JSON')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)


def validate_body(raw):
    if len(raw) > MAX_REQUEST:
        raise ValueError('Request too large')
    body = strict_json(raw)
    if not isinstance(body, dict) or set(body) != {'model', 'stream', 'format', 'prompt', 'options'}:
        raise ValueError('Only existing gateway generation contract allowed')
    if not isinstance(body['model'], str) or not re.fullmatch(r'[a-zA-Z0-9_./:-]{1,128}', body['model']):
        raise ValueError('Model identity required')
    if body['stream'] is not False or body['format'] != 'json' or not isinstance(body['prompt'], str):
        raise ValueError('Bounded non-streaming JSON generation required')
    options = body['options']
    if (not isinstance(options, dict) or set(options) != {'num_predict', 'temperature'} or
            type(options['num_predict']) is not int or not 32 <= options['num_predict'] <= 4096 or
            type(options['temperature']) is not int or options['temperature'] != 0):
        raise ValueError('Frozen gateway generation limits required')
    return body


def upstream(method, path, body=None):
    if (method, path) not in {('GET', '/api/tags'), ('POST', '/api/generate')}:
        raise ValueError('Fixed upstream path required')
    request = Request(TARGET + path, data=body, method=method,
                      headers={'Accept': 'application/json', 'Content-Type': 'application/json'})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=60) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError('Response too large')
    parsed = strict_json(raw)
    if not isinstance(parsed, dict):
        raise ValueError('Object response required')
    return raw


class RelayHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No prompts, model responses, headers or credentials in logs.

    def reply(self, code, raw):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def error(self, code, reason):
        self.reply(code, json.dumps({'error': reason}).encode())

    def do_GET(self):
        self.connection.settimeout(10)
        if self.path == '/__pwos_lan_health':
            # Listener availability only. This MUST NOT claim the PC/provider is online.
            self.reply(200, b'{"transport":"PWOS_RC34_LAN_RELAY_V1","provider_live":false}')
        elif self.path == '/api/tags':
            try:
                self.reply(200, upstream('GET', self.path))
            except Exception:
                self.error(502, 'PC_MODEL_ENDPOINT_UNAVAILABLE')
        else:
            self.error(404, 'UNSUPPORTED_ENDPOINT')

    def do_POST(self):
        self.connection.settimeout(10)
        if self.path != '/api/generate':
            # Consume only a bounded, unambiguous body before closing; otherwise
            # Windows TCP may reset the socket and discard the rejection response.
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) == 1 and lengths[0].isdigit() and int(lengths[0]) <= MAX_REQUEST:
                self.rfile.read(int(lengths[0]))
            self.error(404, 'UNSUPPORTED_ENDPOINT'); return
        lengths = self.headers.get_all('Content-Length', [])
        if (len(lengths) != 1 or not lengths[0].isdigit() or
                not 0 < int(lengths[0]) <= MAX_REQUEST or
                self.headers.get('Transfer-Encoding') is not None or
                self.headers.get_content_type() != 'application/json'):
            if (len(lengths) == 1 and lengths[0].isdigit() and int(lengths[0]) <= MAX_REQUEST
                    and self.headers.get('Transfer-Encoding') is None):
                self.rfile.read(int(lengths[0]))
            self.error(400, 'INVALID_REQUEST'); return
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError('Incomplete body')
            validate_body(raw)
        except Exception:
            self.error(400, 'INVALID_REQUEST'); return
        try:
            self.reply(200, upstream('POST', self.path, raw))
        except Exception:
            self.error(502, 'PC_MODEL_ENDPOINT_UNAVAILABLE')


class RelayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address=BIND):
        self.slots = threading.BoundedSemaphore(2)
        super().__init__(address, RelayHandler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            # Read a bounded request-header packet so closing does not discard
            # the 503 via a TCP reset. Do not spawn an unbounded rejection thread.
            request.settimeout(1)
            try:
                request.recv(8192)
            except TimeoutError:
                pass
            request.sendall(b'HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n')
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release(); raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


if __name__ == '__main__':
    import sys
    if (len(sys.argv) != 1 or os.getuid() != 10001 or
            os.getenv('PWOS_RC34_LAB') != 'SYNTHETIC_ONLY'):
        raise SystemExit('Exact non-root RC34 LAB required')
    RelayServer().serve_forever()
