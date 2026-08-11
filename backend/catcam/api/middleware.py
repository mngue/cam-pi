from __future__ import annotations

import base64
import ipaddress
import secrets

from fastapi.requests import Request
from fastapi.responses import Response
from starlette.middleware.base import BaseHTTPMiddleware

from catcam.config import store

DEFAULT_USER = "admin"


def _configured_credentials() -> tuple[str, str]:
    """Read credentials from config.json on every request.

    The file is the only source. Editing it rotates the password with no
    restart, and there is no second place to check when auth misbehaves.
    `CAMERA_USER`/`CAMERA_PASS` are read once by the store's migration, purely
    to seed the file from a pre-existing systemd unit; after that they are
    ignored.
    """
    auth = store.load()["auth"]
    return auth["username"] or DEFAULT_USER, auth["password"]


def _is_loopback(request: Request) -> bool:
    client = request.client
    if client is None:
        return False
    try:
        return ipaddress.ip_address(client.host).is_loopback
    except ValueError:
        return False


def _credentials_match(header: str, user: str, password: str) -> bool:
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return False
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except Exception:
        return False
    got_user, separator, got_password = decoded.partition(":")
    if not separator:
        return False
    # Both comparisons always run, and both operate on bytes: compare_digest
    # rejects non-ASCII str, and short-circuiting on the username would leak
    # whether it was correct.
    user_ok = secrets.compare_digest(got_user.encode(), user.encode())
    password_ok = secrets.compare_digest(got_password.encode(), password.encode())
    return user_ok and password_ok


def _unauthorized() -> Response:
    return Response(
        status_code=401,
        headers={
            "WWW-Authenticate": 'Basic realm="Cat Cam"',
            "Cache-Control": "no-store",
        },
    )


class BasicAuthMiddleware(BaseHTTPMiddleware):
    """HTTP basic auth in front of every route, including the frontend.

    Fails closed: with no `CAMERA_PASS` configured the app answers only on
    loopback, so a deployment that forgot to set it is visibly broken from the
    network instead of silently serving the camera to it. The loopback
    allowance is a recovery path for the Pi itself, not an auth bypass — once a
    password is set, localhost must authenticate like everyone else.

    Note that basic auth sends credentials as reversible base64. Over plain
    HTTP on a LAN they can be read off the wire; reach the camera over
    Tailscale for an encrypted path.
    """

    async def dispatch(self, request: Request, call_next):
        user, password = _configured_credentials()

        if not password:
            if _is_loopback(request):
                return await call_next(request)
            return _unauthorized()

        if _credentials_match(request.headers.get("Authorization", ""), user, password):
            return await call_next(request)
        return _unauthorized()
