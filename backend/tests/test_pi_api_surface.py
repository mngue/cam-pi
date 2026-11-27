"""The Pi is an API-only camera node since phase 4: no UI, no hub, and every
route jupiter relays to it or forwards to it still answers."""

from tests.helpers import loopback_client
from tests.test_status_health import FakeStateMachine, import_app_with_fakes


def test_root_is_a_text_page_pointing_at_jupiter_and_unknown_paths_are_404(monkeypatch):
    main, _, status = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(status, "get_state_machine", lambda: FakeStateMachine())
    client = loopback_client(main.app)

    root = client.get("/")
    assert root.status_code == 200
    assert root.headers["content-type"].startswith("text/plain")
    assert "jupiter" in root.text

    assert client.get("/index.html").status_code == 404
    assert client.get("/assets/index.js").status_code == 404
    assert client.get("/cameras").status_code == 404


def test_the_routes_jupiter_uses_are_all_registered(monkeypatch):
    main, _, _ = import_app_with_fakes(monkeypatch)
    routes = {(m, r.path) for r in main.app.routes for m in getattr(r, "methods", ())}
    for method, path in [
        ("GET", "/stream"), ("POST", "/stream/stop"), ("GET", "/snapshot"), ("GET", "/status"),
        ("GET", "/settings"), ("PATCH", "/settings"), ("POST", "/recordings/start"),
        ("GET", "/resources/summary"), ("GET", "/resources/daily-report"),
        ("GET", "/recordings"), ("DELETE", "/recordings"), ("POST", "/recordings/{recording_id}/saved"),
        ("GET", "/recordings/{recording_id}"), ("GET", "/recordings/{recording_id}/thumbnail"),
    ]:
        assert (method, path) in routes, (method, path)
