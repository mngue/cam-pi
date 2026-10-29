import json
from datetime import datetime, timedelta, timezone

import pytest

from catcam.archive.config import ArchiveConfig, GIB
from catcam.archive.index import ArchiveIndex, epoch
from catcam.server.app import create_app
from tests.helpers import client_at, loopback_client

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=TZ)
CAMERAS = [
    {"id": "venus", "name": "Venus", "url": "http://venus:8000"},
    {"id": "pi4cam", "name": "Pi4 Cam", "url": "http://pi4cam:8000"},
]


def make_config(tmp_path) -> ArchiveConfig:
    return ArchiveConfig(
        data_dir=tmp_path,
        clips_dir=tmp_path / "clips",
        max_age_days=14,
        max_bytes=100 * GIB,
        min_free_bytes=0,
        analysis_grace_seconds=900,
        page_size=200,
        alert_after_hours=6,
        ntfy_topic="",
    )


def index_row(camera_id, when, **overrides):
    timestamp = when.isoformat(timespec="seconds")
    base = {
        "camera_id": camera_id,
        "id": when.strftime("%Y-%m-%d_%H-%M-%S"),
        "ts": epoch(timestamp),
        "timestamp": timestamp,
        "size": 1000,
        "analyzed": True,
        "has_cat": False,
        "has_human": False,
        "saved": False,
        "archived_at": timestamp,
        "last_seen_at": timestamp,
    }
    base.update(overrides)
    return base


@pytest.fixture
def server(tmp_path):
    config = make_config(tmp_path)
    with ArchiveIndex(config.db_path) as index:
        index.upsert(index_row("venus", NOW - timedelta(hours=1), has_cat=True))
        index.upsert(index_row("venus", NOW - timedelta(hours=2)))
        index.upsert(index_row("pi4cam", NOW - timedelta(minutes=30), size=2000))
        index.record_success("venus", NOW.isoformat(timespec="seconds"))
    app = create_app(config, CAMERAS)
    with loopback_client(app) as client:
        yield client, config


def test_cameras_rewrites_urls_to_this_server(server):
    client, _ = server

    response = client.get("/cameras", headers={"host": "jupiter:8100"})

    assert response.status_code == 200
    assert response.json() == [
        {"id": "venus", "name": "Venus", "url": "http://jupiter:8100/cameras/venus"},
        {"id": "pi4cam", "name": "Pi4 Cam", "url": "http://jupiter:8100/cameras/pi4cam"},
    ]
    # The host the browser used is the host it gets back.
    other = client.get("/cameras", headers={"host": "100.72.48.124:8100"}).json()
    assert other[0]["url"] == "http://100.72.48.124:8100/cameras/venus"


def test_status_reports_the_archive(server):
    client, config = server

    body = client.get("/status").json()

    assert body["role"] == "archive"
    assert body["mode"] == "archive"
    assert body["recording_count"] == 3
    assert body["archive_bytes"] == 4000
    by_cam = {c["camera_id"]: c for c in body["cameras"]}
    assert by_cam["venus"]["count"] == 2 and by_cam["venus"]["last_success_at"]
    assert by_cam["pi4cam"]["count"] == 1
    health = body["health"]
    assert health["last_recording_time"] == (NOW - timedelta(minutes=30)).isoformat(timespec="seconds")
    assert health["audio_available"] is False
    assert "disk_free_gb" in health and "recent_errors" in health
    assert body["inference_backend"] == ("cpu" if config.model_path.exists() else "disabled")


def test_non_tailnet_address_is_rejected(tmp_path):
    app = create_app(make_config(tmp_path), CAMERAS)
    with client_at(app, ("192.168.0.50", 1234)) as client:
        assert client.get("/cameras").status_code == 403
        assert client.get("/status").status_code == 403


def test_unknown_api_paths_are_json_404_not_the_spa_fallback(server):
    """Without this the static catch-all answers any unmatched /cameras/...
    path with index.html and a 200."""
    client, _ = server
    for path in (
        "/cameras/venus/nope",
        "/cameras/venus/recordings/2026-10-29_11-00-00/frames/..%2Fmeta.json",
        "/recordings/junk/deeper",
    ):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.headers["content-type"].startswith("application/json"), path


def test_node_only_root_paths_are_json_404s(server):
    """The feed view's Stats and Settings buttons call these on jupiter's
    root; they must not get index.html back."""
    client, _ = server
    for method, path in (("GET", "/settings"), ("GET", "/resources/summary"),
                         ("GET", "/resources/daily-report"), ("GET", "/stream"),
                         ("POST", "/stream/stop"), ("GET", "/snapshot")):
        response = client.request(method, path)
        assert response.status_code == 404, path
        assert response.headers["content-type"].startswith("application/json"), path


def test_status_reports_recent_errors_from_the_log(server):
    import logging

    client, _ = server
    logging.getLogger("catcam.server.test").error("something broke")

    errors = client.get("/status").json()["health"]["recent_errors"]

    assert any("something broke" in e["message"] for e in errors)


def test_status_reports_analysis_state_and_backend(server, tmp_path):
    client, config = server

    body = client.get("/status").json()

    assert body["analysis"] == {"pending": 0, "analyzed_today": 0}
    assert body["inference_backend"] in ("cpu", "disabled")
    assert body["inference_backend"] == ("cpu" if config.model_path.exists() else "disabled")
