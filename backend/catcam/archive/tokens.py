"""Upload tokens: which camera, if any, a request's bearer token belongs to.

Each camera entry in jupiter's config.json may carry upload_token_sha256.
The token itself lives only in that Pi's config.json; jupiter keeps the
hash and compares in constant time, so reading jupiter's config never
yields a credential.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def camera_for_token(
    cameras_by_id: dict[str, dict[str, Any]], camera_id: str, authorization: str | None
) -> dict[str, Any] | None:
    """The camera named in the path, if the header's token is its token."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    camera = cameras_by_id.get(camera_id)
    expected = camera.get("upload_token_sha256") if camera else None
    if not isinstance(expected, str) or not expected:
        return None
    return camera if hmac.compare_digest(hash_token(token.strip()), expected.lower()) else None
