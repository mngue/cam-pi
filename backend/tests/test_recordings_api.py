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


def test_thumbnail_response_is_cacheable_forever(tmp_path, monkeypatch):
    """The URL carries a ?v= key that flips when analysis promotes a new frame,
    so the bytes behind any one URL never change and revalidating them is a
    wasted round trip per thumbnail per page load."""
    client = recording_client(tmp_path, monkeypatch)
    (tmp_path / "event" / "thumbnail.jpg").write_bytes(b"jpeg-bytes")

    response = client.get("/recordings/event/thumbnail")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_thumbnail_prefers_the_small_derivative(tmp_path, monkeypatch):
    """The list paints an 80px box; serving the full frame ships ~500x the pixels."""
    client = recording_client(tmp_path, monkeypatch)
    (tmp_path / "event" / "thumbnail.jpg").write_bytes(b"full-size-bytes")
    (tmp_path / "event" / "thumbnail_sm.jpg").write_bytes(b"small")

    response = client.get("/recordings/event/thumbnail")

    assert response.status_code == 200
    assert response.content == b"small"


def test_thumbnail_falls_back_to_the_full_frame(tmp_path, monkeypatch):
    """Recordings written before the derivative existed still have to render."""
    client = recording_client(tmp_path, monkeypatch)
    (tmp_path / "event" / "thumbnail.jpg").write_bytes(b"full-size-bytes")

    response = client.get("/recordings/event/thumbnail")

    assert response.status_code == 200
    assert response.content == b"full-size-bytes"


def test_thumbnail_is_404_when_neither_size_exists(tmp_path, monkeypatch):
    client = recording_client(tmp_path, monkeypatch)

    response = client.get("/recordings/event/thumbnail")

    assert response.status_code == 404


def test_detection_frames_are_cacheable_forever(tmp_path, monkeypatch):
    """frames/*.jpg are named for their frame index and never rewritten."""
    client = recording_client(tmp_path, monkeypatch)
    frames_dir = tmp_path / "event" / "frames"
    frames_dir.mkdir()
    (frames_dir / "00042.jpg").write_bytes(b"frame-bytes")

    response = client.get("/recordings/event/frames/00042.jpg")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_range_spanning_many_chunks_is_byte_exact(tmp_path, monkeypatch):
    """The range body is chunked; a payload several chunks long must round trip."""
    from catcam.api import range_response

    payload = bytes(range(256)) * 4096  # 1 MiB, multiple chunks at any sane size
    recording_dir = tmp_path / "big"
    recording_dir.mkdir()
    (recording_dir / "video.mp4").write_bytes(payload)
    client = recording_client(tmp_path, monkeypatch)

    assert range_response.CHUNK_SIZE > 64 * 1024

    response = client.get("/recordings/big", headers={"Range": "bytes=0-"})

    assert response.status_code == 206
    assert response.content == payload


def test_list_sends_offset_timestamps_and_converts_aware_bounds(tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    calls = []

    class ListingStateMachine(FakeStateMachine):
        def get_recordings(self, **kwargs):
            calls.append(kwargs)
            return [{"id": "a", "timestamp": "2026-07-01 12:00:00"}]

    fake_state = types.ModuleType("catcam.state")
    fake_state.get_state_machine = lambda: ListingStateMachine(tmp_path)
    monkeypatch.setitem(sys.modules, "catcam.state", fake_state)
    monkeypatch.delitem(sys.modules, "catcam.api.routes.recordings", raising=False)
    recordings = importlib.import_module("catcam.api.routes.recordings")
    app = FastAPI()
    app.include_router(recordings.router)

    try:
        response = TestClient(app).get(
            "/recordings",
            params={"after": "2026-07-01T04:00:00.000Z", "before": "2026-07-01 13:00:00"},
        )
    finally:
        monkeypatch.undo()
        time.tzset()

    assert response.json()["recordings"][0]["timestamp"] == "2026-07-01T12:00:00-04:00"
    assert calls[0]["after"] == "2026-07-01 00:00:00"
    assert calls[0]["before"] == "2026-07-01 13:00:00"
