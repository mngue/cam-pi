import json
from datetime import datetime, timedelta

import pytest

from catcam.archive.index import ArchiveIndex
from catcam.server.app import create_app
from tests.archive_fakes import fake_bytes
from tests.helpers import loopback_client
from tests.test_server_app import CAMERAS, NOW, index_row, make_config


def write_clip(config, camera_id, rid, *, frames=(), detections=None, thumbnail=True):
    d = config.clips_dir / camera_id / rid
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(fake_bytes(f"{camera_id}:{rid}", 5000))
    if thumbnail:
        (d / "thumbnail_sm.jpg").write_bytes(fake_bytes("thumb", 300))
    for name in frames:
        (d / "frames").mkdir(exist_ok=True)
        (d / "frames" / name).write_bytes(fake_bytes(name, 200))
    if detections is not None:
        (d / "detections.json").write_text(json.dumps(detections))
    (d / "meta.json").write_text("{}")
    return d


@pytest.fixture
def server(tmp_path):
    config = make_config(tmp_path)
    app = create_app(config, CAMERAS)
    forwarded = []

    async def forward(camera, ids):
        if camera["id"] == "pi4cam":
            raise ConnectionError("pi4cam is off")
        forwarded.append((camera["id"], ids))

    with loopback_client(app) as client:
        # After the lifespan, which installs the real relay hook.
        app.state.forward_delete = forward
        yield client, config, forwarded


def seed(config, rows):
    with ArchiveIndex(config.db_path) as index:
        for r in rows:
            index.upsert(r)


def test_per_camera_listing_pages_by_before_like_a_node(server):
    client, config, _ = server
    rows = [index_row("venus", NOW - timedelta(minutes=m)) for m in range(5)]
    seed(config, rows + [index_row("pi4cam", NOW)])

    page1 = client.get("/cameras/venus/recordings?limit=2").json()
    assert [r["id"] for r in page1["recordings"]] == [rows[0]["id"], rows[1]["id"]]
    assert page1["has_more"] is True
    assert page1["recordings"][0]["camera_name"] == "Venus"
    assert page1["recordings"][0]["filename"] == "video.mp4"

    before = page1["recordings"][-1]["timestamp"]
    page2 = client.get(f"/cameras/venus/recordings?limit=2&before={before}").json()
    assert [r["id"] for r in page2["recordings"]] == [rows[2]["id"], rows[3]["id"]]

    page3 = client.get(f"/cameras/venus/recordings?limit=2&before={page2['recordings'][-1]['timestamp']}").json()
    assert [r["id"] for r in page3["recordings"]] == [rows[4]["id"]]
    assert page3["has_more"] is False


def test_all_cameras_feed_interleaves_newest_first_by_cursor(server):
    client, config, _ = server
    seed(config, [
        index_row("venus", NOW - timedelta(minutes=1)),
        index_row("pi4cam", NOW - timedelta(minutes=2), has_cat=True),
        index_row("venus", NOW - timedelta(minutes=3), has_cat=True),
        index_row("pi4cam", NOW - timedelta(minutes=4)),
    ])

    seen = []
    cursor = None
    while True:
        url = "/recordings?limit=3" + (f"&cursor={cursor}" if cursor else "")
        body = client.get(url).json()
        seen.extend((r["camera_name"], r["timestamp"]) for r in body["recordings"])
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break

    assert [c for c, _ in seen] == ["Venus", "Pi4 Cam", "Venus", "Pi4 Cam"]
    assert len(seen) == len(set(seen))

    cats = client.get("/recordings?subject=cat").json()["recordings"]
    assert [r["camera_id"] for r in cats] == ["pi4cam", "venus"]


def test_filters_and_a_bad_cursor(server):
    client, config, _ = server
    seed(config, [index_row("venus", NOW, saved=True), index_row("venus", NOW - timedelta(minutes=1))])

    assert len(client.get("/cameras/venus/recordings?saved=true").json()["recordings"]) == 1
    assert client.get("/cameras/venus/recordings?cursor=garbage!!").json()["recordings"] == []
    assert client.get("/cameras/nope/recordings").status_code == 404


def test_video_supports_range_requests(server):
    client, config, _ = server
    rid = "2026-10-29_11-00-00"
    write_clip(config, "venus", rid)
    video = fake_bytes(f"venus:{rid}", 5000)

    full = client.get(f"/cameras/venus/recordings/{rid}")
    assert full.status_code == 200
    assert full.content == video

    part = client.get(f"/cameras/venus/recordings/{rid}", headers={"range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == video[100:200]
    assert part.headers["content-range"] == "bytes 100-199/5000"

    assert client.get("/cameras/venus/recordings/2020-01-01_00-00-00").status_code == 404
    # A traversal id can't be delivered over HTTP (the router splits on "/"
    # and clients normalise "." and ".." away before sending), so the guard
    # is checked where it lives: the directory resolver refuses anything
    # that isn't a direct child of the camera dir.
    from catcam.recordings.storage import safe_recording_dir

    camera_dir = config.clips_dir / "venus"
    for bad in (".", "..", "../pi4cam", f"{rid}/..", "/etc/passwd"):
        assert safe_recording_dir(camera_dir, bad) is None, bad
    assert safe_recording_dir(camera_dir, rid) == camera_dir / rid


def test_thumbnail_detections_and_frames(server):
    client, config, _ = server
    rid = "2026-10-29_11-00-00"
    write_clip(
        config, "venus", rid,
        frames=("00000.jpg", "00042.jpg"),
        detections={"has_cat": True, "frames": [{"thumbnail": "00042.jpg"}]},
    )

    thumb = client.get(f"/cameras/venus/recordings/{rid}/thumbnail")
    assert thumb.status_code == 200
    assert thumb.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert thumb.content == fake_bytes("thumb", 300)

    dets = client.get(f"/cameras/venus/recordings/{rid}/detections")
    assert dets.json()["has_cat"] is True

    frame = client.get(f"/cameras/venus/recordings/{rid}/frames/00042.jpg")
    assert frame.status_code == 200 and frame.content == fake_bytes("00042.jpg", 200)
    assert frame.headers["cache-control"] == "public, max-age=31536000, immutable"

    # Only NNNNN.jpg is a frame: a sibling file in the clip dir, a name with
    # the wrong shape, and a frame that doesn't exist are all 404.
    assert client.get(f"/cameras/venus/recordings/{rid}/frames/meta.json").status_code == 404
    assert client.get(f"/cameras/venus/recordings/{rid}/frames/video.mp4").status_code == 404
    assert client.get(f"/cameras/venus/recordings/{rid}/frames/0042.jpg").status_code == 404
    assert client.get(f"/cameras/venus/recordings/{rid}/frames/00001.jpg").status_code == 404


def test_unanalyzed_clip_has_no_detections_and_may_lack_a_thumbnail(server):
    client, config, _ = server
    rid = "2026-10-29_11-00-00"
    write_clip(config, "venus", rid, thumbnail=False)

    assert client.get(f"/cameras/venus/recordings/{rid}/detections").status_code == 404
    assert client.get(f"/cameras/venus/recordings/{rid}/thumbnail").status_code == 404


def test_saved_writes_the_archive(server):
    client, config, forwarded = server
    r = index_row("venus", NOW)
    seed(config, [r])

    response = client.post(f"/cameras/venus/recordings/{r['id']}/saved", json={"saved": True})

    assert response.status_code == 200
    assert response.json()["saved"] is True
    with ArchiveIndex(config.db_path) as index:
        row = index.get("venus", r["id"])
        assert row["saved"] is True and row["saved_by_server"] is True

    assert client.post("/cameras/venus/recordings/2020-01-01_00-00-00/saved", json={"saved": True}).status_code == 404


def test_delete_tombstones_removes_and_forwards_skipping_saved(server):
    client, config, forwarded = server
    keep = index_row("venus", NOW - timedelta(minutes=1), saved=True)
    gone = index_row("venus", NOW - timedelta(minutes=2))
    seed(config, [keep, gone])
    for r in (keep, gone):
        write_clip(config, "venus", r["id"])

    response = client.request("DELETE", "/cameras/venus/recordings",
                              json=[gone["id"], keep["id"], gone["id"], "../etc", "2020-01-01_00-00-00"])

    assert response.status_code == 200
    assert response.json() == {"deleted": [gone["id"]], "skipped": [keep["id"]]}
    assert forwarded == [("venus", [gone["id"]])]
    assert not (config.clips_dir / "venus" / gone["id"]).exists()
    assert (config.clips_dir / "venus" / keep["id"]).exists()
    with ArchiveIndex(config.db_path) as index:
        assert index.get("venus", gone["id"]) is None and index.is_pruned("venus", gone["id"])
        assert index.get("venus", keep["id"]) is not None
    assert [r["id"] for r in client.get("/cameras/venus/recordings").json()["recordings"]] == [keep["id"]]


def test_delete_still_succeeds_when_the_pi_is_off(server):
    client, config, forwarded = server
    r = index_row("pi4cam", NOW)
    seed(config, [r])
    write_clip(config, "pi4cam", r["id"])

    response = client.request("DELETE", "/cameras/pi4cam/recordings", json=[r["id"]])

    assert response.status_code == 200 and response.json()["deleted"] == [r["id"]]
    assert forwarded == []


def test_delete_with_nothing_to_delete_forwards_nothing(server):
    client, _, forwarded = server
    assert client.request("DELETE", "/cameras/venus/recordings", json=["2020-01-01_00-00-00"]).json() == {
        "deleted": [], "skipped": [],
    }
    assert forwarded == []
    assert client.request("DELETE", "/cameras/nope/recordings", json=[]).status_code == 404


# -- regressions from the review ------------------------------------------


def test_after_bound_is_honoured_and_strict(server):
    client, config, _ = server
    rows = [index_row("venus", NOW - timedelta(minutes=m)) for m in range(4)]
    seed(config, rows)

    body = client.get(f"/cameras/venus/recordings?after={rows[2]['timestamp']}").json()
    assert [r["id"] for r in body["recordings"]] == [rows[0]["id"], rows[1]["id"]]

    window = client.get(
        f"/cameras/venus/recordings?after={rows[3]['timestamp']}&before={rows[0]['timestamp']}"
    ).json()
    assert [r["id"] for r in window["recordings"]] == [rows[1]["id"], rows[2]["id"]]

    assert client.get("/cameras/venus/recordings?after=yesterday").status_code == 422
    assert client.get("/cameras/venus/recordings?before=2030-13-45").status_code == 422


def test_oversized_cursor_is_an_empty_page_not_a_500(server):
    import base64
    import json as _json

    client, config, _ = server
    seed(config, [index_row("venus", NOW)])
    huge = base64.urlsafe_b64encode(_json.dumps([10**30, "venus", "x"]).encode()).decode().rstrip("=")

    response = client.get(f"/cameras/venus/recordings?cursor={huge}")

    assert response.status_code == 200
    assert response.json()["recordings"] == []


def test_media_routes_refuse_an_unconfigured_camera_id(server, tmp_path):
    """Starlette's {camera_id} matches '..' and uvicorn doesn't normalise
    dot segments, so an unchecked id could resolve beside clips/."""
    client, config, _ = server
    rid = "2026-10-29_11-00-00"
    # Something recording-shaped one level up from clips/, where '..' lands.
    decoy = config.clips_dir.parent / rid
    decoy.mkdir(parents=True)
    (decoy / "video.mp4").write_bytes(b"secret")
    (decoy / "thumbnail_sm.jpg").write_bytes(b"secret")

    # Hand the app a raw scope: HTTP clients normalise '..' before sending.
    import asyncio

    from catcam.server.app import create_app  # noqa: F401  (same app under test)

    async def raw_get(path):
        app = client.app
        status = {}
        body = b""

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            nonlocal body
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            elif message["type"] == "http.response.body":
                body += message.get("body", b"")

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
            "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
            "headers": [(b"host", b"jupiter:8100")], "client": ("127.0.0.1", 4444), "server": ("jupiter", 8100),
        }
        await app(scope, receive, send)
        return status.get("code"), body

    for path in (f"/cameras/../recordings/{rid}", f"/cameras/../recordings/{rid}/thumbnail"):
        code, body = asyncio.run(raw_get(path))
        assert code == 404, path
        assert b"secret" not in body


def test_has_thumbnail_reflects_the_file(server):
    client, config, _ = server
    with_thumb = index_row("venus", NOW)
    without = index_row("venus", NOW - timedelta(minutes=1))
    seed(config, [with_thumb, without])
    write_clip(config, "venus", with_thumb["id"])
    write_clip(config, "venus", without["id"], thumbnail=False)

    rows = {r["id"]: r for r in client.get("/cameras/venus/recordings").json()["recordings"]}

    assert rows[with_thumb["id"]]["has_thumbnail"] is True
    assert rows[without["id"]]["has_thumbnail"] is False


# -- phase 3 -----------------------------------------------------------------


def test_detections_come_from_the_tables(server):
    client, config, _ = server
    r = index_row("venus", NOW, analyzed=False)
    seed(config, [r])
    write_clip(config, "venus", r["id"])
    with ArchiveIndex(config.db_path) as index:
        index.record_analysis("venus", r["id"], has_cat=True, has_human=False, analyzed_at="2026-10-29T12:00:00-04:00",
                              analyzed_by="jupiter", frames=[{"frame_index": 9, "timestamp_sec": 0.9, "thumbnail": "00009.jpg",
                                                              "detections": [{"class": "cat", "confidence": 0.95, "box": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}}]}])

    body = client.get(f"/cameras/venus/recordings/{r['id']}/detections").json()

    assert body["has_cat"] is True and body["analyzed_at"] == "2026-10-29T12:00:00-04:00"
    assert body["frames"][0]["thumbnail"] == "00009.jpg"
    assert body["frames"][0]["detections"][0]["confidence"] == 0.95


def test_detections_fall_back_to_the_file_before_migration(server):
    """A node-analyzed clip copied before phase 3 has analyzed=1 and a
    detections.json but no rows until the next sync migrates it."""
    client, config, _ = server
    r = index_row("venus", NOW, analyzed=True, has_cat=True)
    seed(config, [r])
    write_clip(config, "venus", r["id"], detections={"has_cat": True, "has_human": False, "analyzed_at": "n",
                                                       "frames": [{"frame_index": 3, "timestamp_sec": 0.3, "thumbnail": "00003.jpg", "detections": []}]})

    body = client.get(f"/cameras/venus/recordings/{r['id']}/detections").json()

    assert body["frames"][0]["frame_index"] == 3
    assert client.get(f"/cameras/venus/recordings/{index_row('venus', NOW - timedelta(minutes=1))['id']}/detections").status_code == 404
