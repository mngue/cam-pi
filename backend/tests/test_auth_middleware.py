import base64

import pytest
from fastapi import FastAPI

from catcam.api.middleware import BasicAuthMiddleware
from catcam.config import store
from tests.helpers import LOOPBACK, client_at, isolated_config

LAN = ("192.168.1.50", 4444)


@pytest.fixture(autouse=True)
def no_ambient_credentials(monkeypatch):
    """The middleware ignores the environment, but the store's migration reads it."""
    monkeypatch.delenv("CAMERA_USER", raising=False)
    monkeypatch.delenv("CAMERA_PASS", raising=False)


@pytest.fixture
def app():
    app = FastAPI()
    app.add_middleware(BasicAuthMiddleware)

    @app.get("/status")
    def status():
        return {"ok": True}

    return app


def _auth(user, password):
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _configure(monkeypatch, tmp_path, *, username="admin", password):
    """Write credentials to the config file — the only source the middleware reads."""
    config_file = isolated_config(monkeypatch, tmp_path)
    document = store.default_document()
    document["auth"] = {"username": username, "password": password}
    store.save(document)
    return config_file


def test_unconfigured_deployment_rejects_the_network(app):
    """No configured password must fail closed, not serve the camera to the LAN."""
    response = client_at(app, LAN).get("/status")

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Basic ")


def test_unconfigured_deployment_still_answers_localhost(app):
    """Recovery path: the Pi itself can reach the app to diagnose the misconfiguration."""
    response = client_at(app, LOOPBACK).get("/status")

    assert response.status_code == 200


def test_correct_credentials_are_accepted(app, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path, password="s3cret")

    response = client_at(app, LAN).get("/status", headers=_auth("admin", "s3cret"))

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_custom_username_is_honoured(app, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path, username="michael", password="s3cret")
    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("michael", "s3cret")).status_code == 200
    assert client.get("/status", headers=_auth("admin", "s3cret")).status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no header"),
        pytest.param({"Authorization": "Basic"}, id="scheme only"),
        pytest.param({"Authorization": "Bearer abc"}, id="wrong scheme"),
        pytest.param({"Authorization": "Basic !!!not-base64!!!"}, id="undecodable"),
        pytest.param({"Authorization": "Basic " + base64.b64encode(b"nocolon").decode()}, id="no colon"),
    ],
)
def test_malformed_authorization_headers_are_rejected(app, monkeypatch, tmp_path, headers):
    _configure(monkeypatch, tmp_path, password="s3cret")

    response = client_at(app, LAN).get("/status", headers=headers)

    assert response.status_code == 401


def test_wrong_password_is_rejected_even_from_localhost(app, monkeypatch, tmp_path):
    """The loopback allowance is only for the unconfigured case, not a bypass."""
    _configure(monkeypatch, tmp_path, password="s3cret")

    response = client_at(app, LOOPBACK).get("/status", headers=_auth("admin", "wrong"))

    assert response.status_code == 401


def test_credentials_are_read_per_request(app, monkeypatch, tmp_path):
    """Rotating the password in config.json takes effect without restarting."""
    _configure(monkeypatch, tmp_path, password="old-password")
    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("admin", "old-password")).status_code == 200

    document = store.load()
    document["auth"]["password"] = "new-password"
    store.save(document)

    assert client.get("/status", headers=_auth("admin", "old-password")).status_code == 401
    assert client.get("/status", headers=_auth("admin", "new-password")).status_code == 200


def test_non_ascii_password_is_usable(app, monkeypatch, tmp_path):
    """compare_digest rejects non-ASCII str, so credentials must be compared as bytes."""
    _configure(monkeypatch, tmp_path, password="pässwörd")

    response = client_at(app, LAN).get("/status", headers=_auth("admin", "pässwörd"))

    assert response.status_code == 200


def test_credentials_come_from_the_config_file(app, monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path, username="michael", password="from-file")
    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("michael", "from-file")).status_code == 200
    assert client.get("/status", headers=_auth("admin", "from-file")).status_code == 401


def test_environment_variables_are_ignored(app, monkeypatch, tmp_path):
    """config.json is the only source: a stale CAMERA_PASS in a systemd unit
    must not silently keep working after the operator changes the file."""
    _configure(monkeypatch, tmp_path, password="from-file")
    monkeypatch.setenv("CAMERA_USER", "from-env-user")
    monkeypatch.setenv("CAMERA_PASS", "from-env")

    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("admin", "from-file")).status_code == 200
    assert client.get("/status", headers=_auth("from-env-user", "from-env")).status_code == 401


def test_environment_cannot_unlock_a_config_with_no_password(app, monkeypatch, tmp_path):
    """Seeding from the environment is a one-time migration, not a live fallback.

    Once config.json exists, clearing its password locks the camera down even
    though a stale CAMERA_PASS is still set in the systemd unit.
    """
    _configure(monkeypatch, tmp_path, password="")
    monkeypatch.setenv("CAMERA_PASS", "from-env")

    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("admin", "from-env")).status_code == 401
    assert client.get("/status").status_code == 401


def test_empty_password_in_the_file_still_fails_closed(app, monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)

    assert client_at(app, LAN).get("/status").status_code == 401
    assert client_at(app, LOOPBACK).get("/status").status_code == 200


def test_non_string_password_in_the_file_fails_closed_without_crashing(app, monkeypatch, tmp_path):
    """A hand-edited or corrupted config.json with a non-string password must not
    reach _credentials_match's .encode() calls and raise a 500; it must behave
    like an absent/empty password instead."""
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text('{"auth": {"username": "admin", "password": {"nested": "object"}}, "cameras": [], "settings": {}}')

    assert client_at(app, LAN).get("/status").status_code == 401
    assert client_at(app, LOOPBACK).get("/status").status_code == 200
