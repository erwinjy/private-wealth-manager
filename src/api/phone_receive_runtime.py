"""Reuse the existing HTTPS ingress for the upload-only phone capability.

No new listener, port, login credential or financial read route is exposed.
The public base is a deployment constant, never a request Host header.
"""
from src.api.receive_app import create_receive_app

PUBLIC_BASES = {'home_wifi': 'https://wealth-lan.example.invalid/api',
                'tailscale': 'https://wealth-tailnet.example.invalid/api'}
PUBLIC_BASE = PUBLIC_BASES['home_wifi']


def attach_phone_receive(app):
    app.state.service.receive_public_base_url = PUBLIC_BASE
    app.state.service.receive_public_bases = dict(PUBLIC_BASES)
    app.state.phone_receive_origins = frozenset(base.removesuffix('/api') for base in PUBLIC_BASES.values())
    receiver = create_receive_app(app.state.service)
    paths = {route.path for route in receiver.routes}
    if any(getattr(route, 'path', None) in paths for route in app.routes):
        raise RuntimeError('Duplicate phone receive route refused')
    app.router.routes.extend(receiver.routes)

    @app.middleware('http')
    async def phone_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith('/receive/'):
            response.headers['Content-Security-Policy'] = (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Referrer-Policy'] = 'no-referrer'
        return response
    return app
