"""Shared test helpers."""

from fastapi.testclient import TestClient

LOOPBACK = ("127.0.0.1", 4444)


class FromAddress:
    """ASGI shim that fixes the peer address TestClient cannot set itself."""

    def __init__(self, app, client):
        self.app = app
        self.client = client

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope = dict(scope, client=self.client)
        await self.app(scope, receive, send)


def client_at(app, address):
    return TestClient(FromAddress(app, address))


def loopback_client(app):
    """A client IPAllowlistMiddleware lets through.

    TestClient's own peer address is the string "testclient", which the
    allowlist rejects, so tests that exercise routes rather than access
    control must arrive from an allowed address. Loopback is one.
    """
    return client_at(app, LOOPBACK)
