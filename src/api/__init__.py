"""S04 local application service boundary.

The package intentionally contains no database access.  Routes delegate to
``src.application.services.s04_services`` so the frozen financial core remains
the sole source of accounting truth.
"""

__all__ = ["create_app"]


def __getattr__(name):
    # Lazy import avoids a package-level cycle when the Application Service
    # imports the typed API error helpers.
    if name == "create_app":
        from .app import create_app
        return create_app
    raise AttributeError(name)
