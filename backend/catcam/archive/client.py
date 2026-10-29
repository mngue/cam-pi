"""A thin client for a camera node's /status.

Since phase 4 the archive asks a node one thing, whether it is up and
pushing; clips arrive through ingest. It takes an injected httpx.Client so
tests can use httpx.MockTransport against the fake node in
tests/archive_fakes.py.
"""

from __future__ import annotations

from typing import Any

import httpx

TIMEOUT = httpx.Timeout(10.0)


def make_http_client(**kwargs: Any) -> httpx.Client:
    """The client the archive uses for real nodes. Tests pass transport=."""
    kwargs.setdefault("timeout", TIMEOUT)
    kwargs.setdefault("follow_redirects", False)
    return httpx.Client(**kwargs)


class NodeClient:
    def __init__(self, base_url: str, http: httpx.Client):
        self.base_url = base_url.rstrip("/")
        self.http = http

    def status(self) -> dict[str, Any]:
        """The node's /status. Raises httpx errors on failure."""
        response = self.http.get(f"{self.base_url}/status")
        response.raise_for_status()
        return response.json()
