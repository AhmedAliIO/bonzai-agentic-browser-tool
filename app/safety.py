"""URL/host safety checks for the agent loop.

Two layers:
  1. A *deny* list (always enforced): SSRF-style targets like loopback, link-local,
     private RFC1918 ranges, Azure/GCP metadata IPs.
  2. An *allow* list (optional, narrows scope): per-request `allowed_domains`,
     overlaid on the global `BROWSER_DEFAULT_ALLOWED_DOMAINS`. Allow-list is
     set-narrowing only — request-supplied domains can never widen the global
     allow-list if one is configured.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from .config import get_settings

# RFC1918 + loopback + link-local + ULA. Always denied.
_DEFAULT_DENY_NETS: tuple[ipaddress._BaseNetwork, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),  # link-local incl. cloud metadata
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),  # ULA
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
)


class UnsafeUrlError(ValueError):
    """Raised when a URL is rejected by the safety layer."""


def _hostname_matches(host: str, pattern: str) -> bool:
    """`*.example.com` matches any subdomain; `example.com` matches itself + sub."""
    host = host.lower().strip(".")
    pattern = pattern.lower().strip(".")
    if pattern.startswith("*."):
        suffix = pattern[2:]
        return host == suffix or host.endswith("." + suffix)
    return host == pattern or host.endswith("." + pattern)


def _is_blocked_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(ip in net for net in _DEFAULT_DENY_NETS)


def assert_url_allowed(url: str, request_allowed_domains: list[str] | None = None) -> str:
    """Validate a URL against the deny-then-allow policy. Returns the URL on success."""
    settings = get_settings()
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise UnsafeUrlError(f"Only http/https URLs are allowed (got '{parsed.scheme}').")

    host = (parsed.hostname or "").lower()
    if not host:
        raise UnsafeUrlError("URL has no hostname.")

    # ---- deny layer ----
    blocked_hosts = settings.blocked_hosts_list
    if any(_hostname_matches(host, p) for p in blocked_hosts):
        raise UnsafeUrlError(f"Host '{host}' is on the blocked list.")
    if _is_blocked_ip(host):
        raise UnsafeUrlError(f"Host '{host}' resolves to a blocked IP range.")

    # ---- allow layer ----
    global_allow = settings.default_allowed_domains_list
    request_allow = [d.lower() for d in (request_allowed_domains or []) if d]

    if global_allow and request_allow:
        # Narrow to the intersection of request ∩ global (set-narrowing only).
        effective = [d for d in request_allow if any(_hostname_matches(d, p) for p in global_allow)]
    elif global_allow:
        effective = global_allow
    elif request_allow:
        effective = request_allow
    else:
        effective = []

    if effective and not any(_hostname_matches(host, p) for p in effective):
        raise UnsafeUrlError(
            f"Host '{host}' is not in the allowed-domains list ({effective})."
        )

    return url
