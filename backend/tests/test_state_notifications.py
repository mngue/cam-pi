import logging
import sys
import types

import pytest


@pytest.fixture
def notifications_module(monkeypatch):
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state.notifications", None)
    sys.modules.pop("catcam.state", None)

    from catcam.state import notifications

    yield notifications

    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state.notifications", None)
    sys.modules.pop("catcam.state", None)


def test_send_ntfy_message_posts_expected_request(monkeypatch, notifications_module):
    captured = {}

    def urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout

    monkeypatch.setattr(notifications_module.urllib.request, "urlopen", urlopen)

    notifications_module.send_ntfy_message(
        "cat-topic",
        "Motion Alert",
        "motion detected",
        tags="cat,warning",
    )

    request = captured["request"]
    assert request.full_url == "https://ntfy.sh/cat-topic"
    assert request.get_method() == "POST"
    assert request.data == b"motion detected"
    assert request.get_header("Title") == "Motion Alert"
    assert request.get_header("Tags") == "cat,warning"
    assert captured["timeout"] == 5


def test_send_ntfy_message_logs_warning_on_failure(monkeypatch, caplog, notifications_module):
    def urlopen(request, timeout):
        raise RuntimeError("network down")

    monkeypatch.setattr(notifications_module.urllib.request, "urlopen", urlopen)

    with caplog.at_level(logging.WARNING, logger="catcam.state.notifications"):
        notifications_module.send_ntfy_message("cat-topic", "Motion Alert", "motion detected")

    assert "Failed to send ntfy notification: network down" in caplog.text
