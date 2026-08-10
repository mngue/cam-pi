import importlib
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


class FakeStateMachine:
    def __init__(self, recordings_dir):
        self.recordings_dir = recordings_dir


def recording_client(tmp_path, monkeypatch):
    recording_dir = tmp_path / "event"
    recording_dir.mkdir()
    (recording_dir / "video.mp4").write_bytes(b"0123456789")

    fake_state = types.ModuleType("catcam.state")
    fake_state.get_state_machine = lambda: FakeStateMachine(tmp_path)
    monkeypatch.setitem(sys.modules, "catcam.state", fake_state)
    monkeypatch.delitem(sys.modules, "catcam.api.routes.recordings", raising=False)
    recordings = importlib.import_module("catcam.api.routes.recordings")

    app = FastAPI()
    app.include_router(recordings.router)
    return TestClient(app)


@pytest.mark.parametrize(
    ("range_header", "expected_range", "expected_body"),
    [
        ("bytes=2-5", "bytes 2-5/10", b"2345"),
        ("bytes=7-", "bytes 7-9/10", b"789"),
        ("bytes=-3", "bytes 7-9/10", b"789"),
    ],
)
def test_recording_endpoint_serves_requested_byte_range(
    tmp_path,
    monkeypatch,
    range_header,
    expected_range,
    expected_body,
):
    client = recording_client(tmp_path, monkeypatch)

    response = client.get("/recordings/event", headers={"Range": range_header})

    assert response.status_code == 206
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"] == expected_range
    assert response.headers["content-length"] == str(len(expected_body))
    assert response.content == expected_body


def test_recording_endpoint_rejects_range_beyond_end_of_file(tmp_path, monkeypatch):
    client = recording_client(tmp_path, monkeypatch)

    response = client.get("/recordings/event", headers={"Range": "bytes=20-30"})

    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */10"


def test_thumbnail_response_asks_browsers_to_revalidate(tmp_path, monkeypatch):
    """Thumbnails are overwritten after analysis, so a cached copy goes stale."""
    client = recording_client(tmp_path, monkeypatch)
    (tmp_path / "event" / "thumbnail.jpg").write_bytes(b"jpeg-bytes")

    response = client.get("/recordings/event/thumbnail")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
