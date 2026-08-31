"""Access control: only Tailscale and loopback clients may reach the app."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from tests.helpers import client_at


@pytest.fixture(autouse=True)
def _ignore_developer_allowlist(monkeypatch):
    """A real CATCAM_ALLOWED_NETWORKS in the environment would mask denials."""
    monkeypatch.delenv("CATCAM_ALLOWED_NETWORKS", raising=False)

from catcam.api.middleware import IPAllowlistMiddleware, is_allowed_host, load_allowed_networks


def build_client(client_host: str, **kwargs) -> TestClient:
    app = FastAPI()
    app.add_middleware(IPAllowlistMiddleware, **kwargs)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    return client_at(app, (client_host, 40000))


def test_allows_tailscale_ipv4_client():
    assert build_client("100.101.102.103").get("/ping").status_code == 200


def test_allows_tailscale_ipv6_client():
    assert build_client("fd7a:115c:a1e0::1234").get("/ping").status_code == 200


def test_allows_loopback_client():
    assert build_client("127.0.0.1").get("/ping").status_code == 200


def test_allows_ipv6_loopback_client():
    assert build_client("::1").get("/ping").status_code == 200


def test_blocks_private_lan_client():
    assert build_client("192.168.1.50").get("/ping").status_code == 403


def test_blocks_public_internet_client():
    assert build_client("203.0.113.7").get("/ping").status_code == 403


def test_blocks_address_just_below_tailscale_range():
    assert build_client("100.63.255.255").get("/ping").status_code == 403


def test_allows_both_ends_of_tailscale_range():
    assert build_client("100.64.0.0").get("/ping").status_code == 200
    assert build_client("100.127.255.255").get("/ping").status_code == 200


def test_denied_response_carries_no_basic_auth_challenge():
    response = build_client("192.168.1.50").get("/ping")
    assert "www-authenticate" not in response.headers


def test_forwarded_for_header_cannot_spoof_an_allowed_address():
    response = build_client("192.168.1.50").get(
        "/ping", headers={"X-Forwarded-For": "100.64.1.1"}
    )
    assert response.status_code == 403


def test_blocks_client_with_no_address():
    assert is_allowed_host(None, load_allowed_networks()) is False


def test_blocks_client_with_unparseable_address():
    assert is_allowed_host("testclient", load_allowed_networks()) is False


def test_env_var_extends_the_allowlist(monkeypatch):
    monkeypatch.setenv("CATCAM_ALLOWED_NETWORKS", "192.168.1.0/24")
    assert build_client("192.168.1.50").get("/ping").status_code == 200


def test_env_var_accepts_a_bare_address(monkeypatch):
    monkeypatch.setenv("CATCAM_ALLOWED_NETWORKS", "203.0.113.7")
    assert build_client("203.0.113.7").get("/ping").status_code == 200
    assert build_client("203.0.113.8").get("/ping").status_code == 403


def test_unparseable_env_entries_are_skipped_without_dropping_valid_ones(monkeypatch):
    monkeypatch.setenv("CATCAM_ALLOWED_NETWORKS", "not-a-cidr, 192.168.1.0/24 ,")
    assert build_client("192.168.1.50").get("/ping").status_code == 200
    assert build_client("127.0.0.1").get("/ping").status_code == 200


def test_explicit_networks_argument_replaces_the_defaults():
    client = build_client("10.1.2.3", networks=["10.0.0.0/8"])
    assert client.get("/ping").status_code == 200
    assert build_client("100.64.1.1", networks=["10.0.0.0/8"]).get("/ping").status_code == 403
