"""Web-security policies with deterministic, testable failure behavior."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
        "object-src 'none'; form-action 'self'; img-src 'self' data:; "
        "connect-src 'self'; style-src 'self'; script-src 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class UrlPolicyError(ValueError):
    pass


def validate_outbound_url(url: str, *, allowed_hosts: set[str]) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise UrlPolicyError("only credential-free HTTPS URLs are allowed")
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname not in {item.rstrip('.').lower() for item in allowed_hosts}:
        raise UrlPolicyError("host is not allowlisted")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return url
    if (address.is_private or address.is_loopback or address.is_link_local or
            address.is_multicast or address.is_reserved or address.is_unspecified):
        raise UrlPolicyError("non-public address is blocked")
    return url


def sanitize_untrusted_text(value: str, *, maximum: int = 4096) -> str:
    # The UI renders this as text, never HTML. Removing control characters also
    # keeps imported evidence out of log/control-channel injection paths.
    return "".join(ch for ch in value[:maximum] if ch in "\n\t" or ord(ch) >= 32)


def redact_mapping(value: dict) -> dict:
    denied = ("token", "secret", "password", "credential", "authorization", "cookie")
    return {key: "[REDACTED]" if any(part in key.lower() for part in denied) else item
            for key, item in value.items()}
