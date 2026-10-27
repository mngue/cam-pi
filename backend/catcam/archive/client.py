"""A thin client for a camera node's existing HTTP API.

Phase 1 changes nothing on the Pis, so this speaks the API the nodes already
serve (catcam/api/routes/recordings.py and status.py) and only ever issues
GET requests. It takes an injected httpx.Client so tests can use
httpx.MockTransport against the fake node in tests/archive_fakes.py.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: Connect/write/pool timeouts are short; reads allow for a 10 MB clip over a
#: weak Wi-Fi link.
TIMEOUT = httpx.Timeout(10.0, read=60.0)


class ShortDownload(Exception):
    """The body ended before Content-Length said it would."""


def make_http_client(**kwargs: Any) -> httpx.Client:
    """The client the archive uses for real nodes. Tests pass transport=."""
    kwargs.setdefault("timeout", TIMEOUT)
    kwargs.setdefault("follow_redirects", False)
    return httpx.Client(**kwargs)


class NodeClient:
    def __init__(self, base_url: str, http: httpx.Client):
        self.base_url = base_url.rstrip("/")
        self.http = http

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def status(self) -> dict[str, Any]:
        """The node's /status. Raises httpx errors on failure."""
        response = self.http.get(self._url("/status"))
        response.raise_for_status()
        return response.json()

    def iter_recordings(
        self,
        page_size: int,
        *,
        saved: bool | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield recordings newest first, following the node's before cursor.

        The node pages on timestamp < before, which is safe only because a
        node's timestamps are unique to the second. Values go through params=
        so the +HH:MM offset in a timestamp is escaped.
        """
        before: str | None = None
        while True:
            params: dict[str, Any] = {"limit": page_size}
            if before is not None:
                params["before"] = before
            if saved is not None:
                params["saved"] = "true" if saved else "false"
            response = self.http.get(self._url("/recordings"), params=params)
            response.raise_for_status()
            payload = response.json()
            rows = payload.get("recordings", [])
            yield from rows
            if not payload.get("has_more") or not rows:
                return
            before = rows[-1]["timestamp"]

    def detections(self, recording_id: str) -> dict[str, Any] | None:
        """The analysis payload, or None if the node hasn't analyzed the clip."""
        response = self.http.get(self._url(f"/recordings/{recording_id}/detections"))
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def download(self, path: str, dest: Path) -> int | None:
        """Stream a file to dest, or return None if the node answers 404.

        Writes to dest.part and renames into place only once the body is
        complete, so a reader never sees a truncated file. The byte count is
        checked against Content-Length when the node sends one; a short body
        removes the .part and raises ShortDownload.
        """
        part = dest.with_name(dest.name + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self.http.stream("GET", self._url(path)) as response:
            if response.status_code == 404:
                return None
            response.raise_for_status()
            expected = response.headers.get("content-length")
            written = 0
            try:
                with part.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
                        written += len(chunk)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
        if expected is not None and written != int(expected):
            part.unlink(missing_ok=True)
            raise ShortDownload(f"{path}: got {written} of {expected} bytes")
        os.replace(part, dest)
        return written
