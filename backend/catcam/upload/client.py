"""jupiter's /ingest routes, from the Pi's side.

Status codes become exceptions so the worker's loop reads as policy:
Forbidden stops it, AlreadyStored and Declined mark the clip, Retryable
backs off, Rejected gives up on that clip only.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx

CHUNK = 256 * 1024
TIMEOUT = httpx.Timeout(10.0, write=120.0, read=60.0)


class Forbidden(Exception):
    """jupiter doesn't accept this Pi's address for this camera."""


class AlreadyStored(Exception):
    pass


class Declined(Exception):
    """jupiter has deleted this clip, or never wants it."""


class Retryable(Exception):
    """jupiter is off, overloaded or out of disk: try later."""


class Rejected(Exception):
    """jupiter refused this clip for good (a 4xx about the clip itself)."""


class Aborted(Exception):
    """A viewer appeared mid-upload."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK * 4):
            digest.update(chunk)
    return digest.hexdigest()


def make_http_client(**kwargs: Any) -> httpx.Client:
    kwargs.setdefault("timeout", TIMEOUT)
    return httpx.Client(**kwargs)


def _raise_for(response: httpx.Response) -> None:
    code = response.status_code
    if code == 403:
        raise Forbidden(response.text[:200])
    if code == 409:
        raise AlreadyStored()
    if code == 410:
        raise Declined()
    if code >= 500:
        raise Retryable(f"HTTP {code}")
    if code >= 400:
        raise Rejected(f"HTTP {code}: {response.text[:200]}")


class IngestClient:
    def __init__(self, url: str, camera_id: str, http: httpx.Client):
        self.base = f"{url.rstrip('/')}/ingest/{camera_id}"
        self.http = http

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.http.request(method, self.base + path, **kwargs)
        except httpx.HTTPError as exc:
            raise Retryable(f"{type(exc).__name__}: {exc}") from exc
        _raise_for(response)
        return response

    def check(self, clips: list[dict[str, Any]]) -> dict[str, list[str]]:
        """clips: [{"id", "saved"}] -> {"have", "want", "decline"}."""
        return self._request("POST", "/check", json={"clips": clips}).json()

    def put_file(
        self,
        rid: str,
        name: str,
        source: Path | bytes,
        sha256: str,
        size: int,
        *,
        saved: bool,
        should_abort: Callable[[], bool],
    ) -> None:
        """Stream a file, or send bytes already read (a small file another
        thread may replace, whose hash and size must describe exactly what
        is sent)."""
        headers = {"X-Content-SHA256": sha256, "Content-Length": str(size)}
        if saved:
            headers["X-Recording-Saved"] = "true"

        def body() -> Iterator[bytes]:
            if isinstance(source, bytes):
                for start in range(0, len(source), CHUNK):
                    if should_abort():
                        raise Aborted()
                    yield source[start : start + CHUNK]
                return
            with source.open("rb") as handle:
                while chunk := handle.read(CHUNK):
                    if should_abort():
                        raise Aborted()
                    yield chunk

        self._request("PUT", f"/{rid}/files/{name}", content=body(), headers=headers)

    def commit(self, rid: str, body: dict[str, Any]) -> bool:
        """True if jupiter stored it now, False if it already had it."""
        return self._request("POST", f"/{rid}/commit", json=body).status_code == 201
