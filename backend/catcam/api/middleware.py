from __future__ import annotations

import base64
import os
import secrets

from fastapi.requests import Request
from fastapi.responses import Response
from starlette.middleware.base import BaseHTTPMiddleware


_AUTH_USER = os.environ.get("CAMERA_USER", "admin")
_AUTH_PASS = os.environ.get("CAMERA_PASS", "")


class BasicAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not _AUTH_PASS:
            return await call_next(request)
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:]).decode()
                user, _, password = decoded.partition(":")
                if secrets.compare_digest(user, _AUTH_USER) and secrets.compare_digest(password, _AUTH_PASS):
                    return await call_next(request)
            except Exception:
                pass
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Cat Cam"'},
        )
