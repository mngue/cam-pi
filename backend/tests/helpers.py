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
    """A client BasicAuthMiddleware lets through when no password is configured.

    Auth fails closed, so tests that exercise routes rather than auth must
    either send credentials or arrive on loopback. This is the latter.
    """
    return client_at(app, LOOPBACK)


def isolated_config(monkeypatch, tmp_path):
    """Point the config store at tmp_path so tests never touch the real files."""
    from catcam.config import store

    config_file = tmp_path / "config.json"
    monkeypatch.setattr(store, "CONFIG_FILE", config_file)
    monkeypatch.setattr(store, "LEGACY_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(store, "LEGACY_CAMERAS_FILE", tmp_path / "cameras.json")
    monkeypatch.delenv("CAMERA_USER", raising=False)
    monkeypatch.delenv("CAMERA_PASS", raising=False)
    return config_file
