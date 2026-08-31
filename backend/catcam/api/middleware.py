"""Network-level access control.

The app has no password. Access is restricted to clients that reach it over
Tailscale, plus loopback so that a dev server (or an SSH tunnel) on the Pi
itself keeps working. See CLAUDE.md for the development workflow.
"""

from __future__ import annotations

import ipaddress
import logging
import os

from fastapi.requests import Request
from fastapi.responses import Response
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# Tailscale hands out addresses from the CGNAT range (v4) and its own ULA
# prefix (v6). Loopback covers the Vite dev server and `ssh -L` tunnels.
DEFAULT_ALLOWED_NETWORKS = (
    "100.64.0.0/10",
    "fd7a:115c:a1e0::/48",
    "127.0.0.0/8",
    "::1/128",
)

EXTRA_NETWORKS_ENV = "CATCAM_ALLOWED_NETWORKS"


def parse_networks(values) -> tuple[Network, ...]:
    """Parse CIDRs or bare addresses, skipping anything unparseable."""
    networks: list[Network] = []
    for value in values:
        value = value.strip()
        if not value:
            continue
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            logger.warning("Ignoring unparseable allowed network %r", value)
    return tuple(networks)


def load_allowed_networks() -> tuple[Network, ...]:
    extra = os.environ.get(EXTRA_NETWORKS_ENV, "").split(",")
    return parse_networks([*DEFAULT_ALLOWED_NETWORKS, *extra])


def is_allowed_host(host: str | None, networks) -> bool:
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in networks)


class IPAllowlistMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, networks=None):
        super().__init__(app)
        self._networks = (
            parse_networks(networks) if networks is not None else load_allowed_networks()
        )

    async def dispatch(self, request: Request, call_next):
        # Deliberately uses the real peer address, never X-Forwarded-For:
        # nothing proxies this app, so a forwarded header is only ever a spoof.
        host = request.client.host if request.client else None
        if not is_allowed_host(host, self._networks):
            logger.warning("Denied request from %s to %s", host, request.url.path)
            return Response(status_code=403)
        return await call_next(request)
