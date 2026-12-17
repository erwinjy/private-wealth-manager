"""Opt-in lifecycle for the existing deployment-only PC transport.

The S12 Gateway remains the only model registry/router. A running listener is
never evidence that its upstream provider is live. No inference on startup.
"""
from contextlib import asynccontextmanager
import os
import threading

PROFILE = 'PC_OLLAMA_192_168_31_183'
ENVIRONMENT = 'PWOS_AI_LAN_RELAY_PROFILE'


def attach_local_ai_transport(app):
    profile = os.getenv(ENVIRONMENT)
    if profile is None:
        return app
    if profile != PROFILE:
        raise RuntimeError('Explicit enrolled local AI transport profile required')
    if os.name != 'posix' or os.geteuid() != 10001:
        raise RuntimeError('Non-root application transport required')
    # Byte-identical reuse of the reviewed relay. No remote URL is accepted
    # from requests, registry entries, environment, or caller-supplied argv.
    from src.api.local_ai_relay import RelayServer
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(instance):
        server = RelayServer()
        thread = threading.Thread(target=server.serve_forever,
                                  name='pwos-local-ai-transport', daemon=True)
        try:
            thread.start()
            async with previous(instance) as state:
                yield state
        finally:
            # No new requests after shutdown. The reused server bounds running
            # calls and threads; those threads never own accounting authority.
            if thread.is_alive():
                server.shutdown()
            server.server_close()
            if thread.ident is not None:
                thread.join(timeout=5)
                if thread.is_alive():
                    raise RuntimeError('Local AI transport did not stop')

    app.router.lifespan_context = lifespan
    return app
