import asyncio
import hashlib
import json
import os
import tracemalloc
from datetime import timedelta

import pytest

from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex
from catcam.server import ingest
from catcam.server.app import create_app
from tests.archive_fakes import fake_bytes
from tests.helpers import client_at
from tests.test_server_app import NOW, make_config

VENUS_IP = "100.64.0.11"
CAMERAS = [
    {"id": "venus", "name": "Venus", "url": "http://venus:8000", "upload_from": [VENUS_IP, "fd7a:115c:a1e0::b"]},
    {"id": "pi4cam", "name": "Pi4 Cam", "url": "http://pi4cam:8000", "upload_from": "100.64.0.12"},
    {"id": "officepi", "name": "Office", "url": "http://officepi:8000"},
]


def venus_client(app):
    return client_at(app, (VENUS_IP, 4444))
RID = NOW.strftime("%Y-%m-%d_%H-%M-%S")
VIDEO = fake_bytes("video", 50_000)
THUMB = fake_bytes("thumb", 900)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "_now", lambda: NOW)
    config = make_config(tmp_path)
    app = create_app(config, CAMERAS)
    with venus_client(app) as client:
        yield client, config, app


def put(client, name, data, rid=RID, headers=None):
    return client.put(
        f"/ingest/venus/{rid}/files/{name}",
        content=data,
        headers={"X-Content-SHA256": sha(data), **(headers or {})},
    )


def commit_body(rid=RID, *, video=VIDEO, thumb=THUMB, saved=False, when=NOW):
    files = {"video.mp4": {"sha256": sha(video), "size": len(video)}}
    if thumb is not None:
        files["thumbnail_sm.jpg"] = {"sha256": sha(thumb), "size": len(thumb)}
    return {"timestamp": when.isoformat(timespec="seconds"), "saved": saved, "files": files}


def push(client, rid=RID, when=NOW, saved=False):
    assert put(client, "video.mp4", VIDEO, rid=rid).status_code == 204
    assert put(client, "thumbnail_sm.jpg", THUMB, rid=rid).status_code == 204
    return client.post(f"/ingest/venus/{rid}/commit", json=commit_body(rid, when=when, saved=saved))


def test_check_put_commit_stores_a_clip_the_ui_serves(rig):
    client, config, _ = rig
    assert client.post("/ingest/venus/check", json={"clips": [{"id": RID}]}).json() == {
        "have": [], "want": [RID], "decline": [],
    }

    response = push(client)

    assert response.status_code == 201 and response.json() == {"status": "stored"}
    d = config.clips_dir / "venus" / RID
    assert sorted(p.name for p in d.iterdir()) == ["meta.json", "thumbnail_sm.jpg", "video.mp4"]
    assert (d / "video.mp4").read_bytes() == VIDEO
    assert json.loads((d / "meta.json").read_text())["camera_id"] == "venus"
    assert not (config.clips_dir / "venus" / f"{RID}.incoming").exists()
    with ArchiveIndex(config.db_path) as index:
        row = index.get("venus", RID)
    assert row["analyzed"] is False and row["saved"] is False and row["size"] == directory_bytes(d)
    listed = client.get("/cameras/venus/recordings").json()["recordings"]
    assert [r["id"] for r in listed] == [RID] and listed[0]["has_thumbnail"] is True
    assert client.get(f"/cameras/venus/recordings/{RID}").content == VIDEO


def directory_bytes(d):
    return sum(p.stat().st_size for p in d.iterdir() if p.is_file())


def test_commit_is_idempotent_and_a_stored_clip_is_have(rig):
    client, _, _ = rig
    assert push(client).status_code == 201

    again = client.post(f"/ingest/venus/{RID}/commit", json=commit_body())
    assert again.status_code == 200 and again.json() == {"status": "stored"}
    assert put(client, "video.mp4", VIDEO).status_code == 409
    assert client.post("/ingest/venus/check", json={"clips": [{"id": RID}]}).json()["have"] == [RID]


def test_thumbnail_is_optional(rig):
    client, config, _ = rig
    assert put(client, "video.mp4", VIDEO).status_code == 204
    response = client.post(f"/ingest/venus/{RID}/commit", json=commit_body(thumb=None))
    assert response.status_code == 201
    assert not (config.clips_dir / "venus" / RID / "thumbnail_sm.jpg").exists()


@pytest.mark.parametrize(
    "peer, camera",
    [
        (VENUS_IP, "pi4cam"),  # venus pushing as pi4cam
        (VENUS_IP, "officepi"),  # a camera with no upload_from
        (VENUS_IP, "nope"),
        ("127.0.0.1", "venus"),  # allowed by the allowlist, but not venus
        ("100.64.0.99", "venus"),  # another tailnet device
    ],
)
def test_only_the_cameras_own_address_may_push(tmp_path, peer, camera):
    app = create_app(make_config(tmp_path), CAMERAS)
    with client_at(app, (peer, 4444)) as client:
        assert client.post(f"/ingest/{camera}/check", json={"clips": []}).status_code == 403
        assert client.put(f"/ingest/{camera}/{RID}/files/video.mp4", content=b"x",
                          headers={"X-Content-SHA256": sha(b"x")}).status_code == 403
        assert client.post(f"/ingest/{camera}/{RID}/commit", json=commit_body()).status_code == 403


def test_a_cameras_ipv6_address_works_too(tmp_path):
    app = create_app(make_config(tmp_path), CAMERAS)
    with client_at(app, ("fd7a:115c:a1e0::b", 4444)) as client:
        assert client.post("/ingest/venus/check", json={"clips": []}).status_code == 200


def test_bad_ids_and_names_are_refused(rig):
    client, _, _ = rig
    assert client.post("/ingest/venus/check", json={"clips": [{"id": "../x"}]}).status_code == 422
    assert put(client, "video.mp4", VIDEO, rid="2026-13-01_00-00-00").status_code == 422
    assert put(client, "evil.sh", VIDEO).status_code == 422
    assert client.put(f"/ingest/venus/{RID}/files/video.mp4", content=b"x").status_code == 422
    too_many = {"clips": [{"id": RID}] * (ingest.MAX_CHECK_IDS + 1)}
    assert client.post("/ingest/venus/check", json=too_many).status_code == 422


def test_hash_mismatch_is_422_and_leaves_no_part(rig):
    client, config, _ = rig
    response = client.put(f"/ingest/venus/{RID}/files/video.mp4", content=VIDEO,
                          headers={"X-Content-SHA256": sha(b"other")})
    assert response.status_code == 422
    staging = config.clips_dir / "venus" / f"{RID}.incoming"
    assert list(staging.iterdir()) == []


def test_oversize_is_413(rig, monkeypatch):
    client, config, _ = rig
    monkeypatch.setattr(ingest, "MAX_FILE_BYTES", 1000)
    assert put(client, "video.mp4", VIDEO).status_code == 413
    assert list((config.clips_dir / "venus" / f"{RID}.incoming").iterdir()) == []


def test_low_disk_is_507(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest, "_now", lambda: NOW)
    config = ArchiveConfig(**{**make_config(tmp_path).__dict__, "min_free_bytes": 10**18})
    with venus_client(create_app(config, CAMERAS)) as client:
        assert put(client, "video.mp4", VIDEO).status_code == 507


def test_commit_refuses_a_mismatch_and_keeps_staging_for_a_retry(rig):
    client, config, _ = rig
    assert put(client, "video.mp4", VIDEO).status_code == 204
    body = commit_body(thumb=None)
    body["files"]["video.mp4"]["size"] += 1
    assert client.post(f"/ingest/venus/{RID}/commit", json=body).status_code == 422
    assert (config.clips_dir / "venus" / f"{RID}.incoming" / "video.mp4").exists()

    missing = commit_body()  # declares a thumbnail never sent
    assert client.post(f"/ingest/venus/{RID}/commit", json=missing).status_code == 422
    assert client.post(f"/ingest/venus/{RID}/commit", json=commit_body(thumb=None)).status_code == 201


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.update(timestamp=NOW.replace(tzinfo=None).isoformat()),  # no offset
        lambda b: b.update(timestamp=(NOW + timedelta(seconds=1)).isoformat()),  # not the id
        lambda b: b.update(timestamp="yesterday"),
        lambda b: b["files"].pop("video.mp4"),
        lambda b: b["files"].update({"x.txt": {"sha256": "0" * 64, "size": 1}}),
    ],
)
def test_commit_validates_its_body(rig, mutate):
    client, _, _ = rig
    body = commit_body()
    mutate(body)
    assert client.post(f"/ingest/venus/{RID}/commit", json=body).status_code == 422


def test_a_deleted_clip_is_declined_everywhere_even_if_saved(rig):
    client, config, _ = rig
    assert push(client).status_code == 201
    with ArchiveIndex(config.db_path) as index:
        index.prune("venus", RID, reason="user", at=NOW.isoformat())

    check = client.post("/ingest/venus/check", json={"clips": [{"id": RID, "saved": True}]})
    assert check.json()["decline"] == [RID]
    assert put(client, "video.mp4", VIDEO, headers={"X-Recording-Saved": "true"}).status_code == 410
    assert client.post(f"/ingest/venus/{RID}/commit", json=commit_body(saved=True)).status_code == 410


def test_a_clip_tombstoned_after_its_puts_is_declined_at_commit(rig):
    """A retry resending a clip that was stored and then deleted while the
    Pi wasn't listening: the PUTs got through before the tombstone."""
    client, config, _ = rig
    assert put(client, "video.mp4", VIDEO).status_code == 204
    assert put(client, "thumbnail_sm.jpg", THUMB).status_code == 204
    with ArchiveIndex(config.db_path) as index:
        index.conn.execute(
            "INSERT INTO pruned (camera_id, id, ts, reason, pruned_at) VALUES ('venus', ?, 0, 'user', 'x')", (RID,)
        )

    response = client.post(f"/ingest/venus/{RID}/commit", json=commit_body())

    assert response.status_code == 410
    assert not (config.clips_dir / "venus" / RID).exists()
    assert not (config.clips_dir / "venus" / f"{RID}.incoming").exists()
    with ArchiveIndex(config.db_path) as index:
        assert index.get("venus", RID) is None


def test_a_delete_between_rename_and_index_wins(rig, monkeypatch):
    client, config, _ = rig
    real = ArchiveIndex.insert_unless_pruned

    def delete_first(self, row):
        self.conn.execute(
            "INSERT INTO pruned (camera_id, id, ts, reason, pruned_at) VALUES (?, ?, 0, 'user', 'x')",
            (row["camera_id"], row["id"]),
        )
        return real(self, row)

    monkeypatch.setattr(ArchiveIndex, "insert_unless_pruned", delete_first)
    assert push(client).status_code == 410
    assert not (config.clips_dir / "venus" / RID).exists()


def test_the_window_declines_old_unsaved_clips_but_wants_saved_ones(rig):
    client, _, _ = rig
    old = NOW - timedelta(days=20)
    old_id = old.strftime("%Y-%m-%d_%H-%M-%S")
    check = client.post("/ingest/venus/check", json={"clips": [{"id": old_id}, {"id": old_id, "saved": True}]}).json()
    assert check == {"have": [], "want": [old_id], "decline": [old_id]}
    assert put(client, "video.mp4", VIDEO, rid=old_id).status_code == 410
    assert put(client, "video.mp4", VIDEO, rid=old_id, headers={"X-Recording-Saved": "true"}).status_code == 204
    response = client.post(f"/ingest/venus/{old_id}/commit", json=commit_body(old_id, thumb=None, when=old, saved=True))
    assert response.status_code == 201


def test_an_existing_folder_is_never_replaced(rig):
    client, config, _ = rig
    d = config.clips_dir / "venus" / RID
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(b"original")
    (d / "meta.json").write_text("{}")

    assert push(client).status_code == 200
    assert (d / "video.mp4").read_bytes() == b"original"
    assert not (config.clips_dir / "venus" / f"{RID}.incoming").exists()


def test_stale_staging_is_removed_and_fresh_staging_kept(tmp_path):
    config = make_config(tmp_path)
    stale = config.clips_dir / "venus" / "2026-10-29_09-00-00.incoming"
    fresh = config.clips_dir / "venus" / "2026-10-29_11-59-00.incoming"
    for d in (stale, fresh):
        d.mkdir(parents=True)
    now = 2_000_000.0
    os.utime(stale, (now - ingest.STALE_INCOMING_SECONDS - 1,) * 2)
    os.utime(fresh, (now - 10,) * 2)

    assert ingest.remove_stale_staging(config, now=now) == 1
    assert fresh.exists() and not stale.exists()


def test_unknown_ingest_paths_are_json_404s(rig):
    client, _, _ = rig
    response = client.put("/ingest/venus/whatever")
    assert response.status_code in (404, 405)
    assert response.headers["content-type"].startswith("application/json")


def test_a_64_mb_put_is_streamed_not_buffered(tmp_path, monkeypatch):
    """Through the whole middleware stack, by raw ASGI so no test client
    buffers the body: the peak Python allocation stays far under its size."""
    monkeypatch.setattr(ingest, "_now", lambda: NOW)
    config = make_config(tmp_path)
    app = create_app(config, CAMERAS)
    chunk = b"\x5a" * (256 * 1024)
    count = 256  # 64 MB
    digest = hashlib.sha256()
    for _ in range(count):
        digest.update(chunk)
    sent = []

    async def drive():
        state = {"i": 0}

        async def receive():
            i = state["i"]
            state["i"] += 1
            if i < count:
                return {"type": "http.request", "body": chunk, "more_body": True}
            if i == count:
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.sleep(3600)

        async def send(message):
            sent.append(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT",
            "scheme": "http", "path": f"/ingest/venus/{RID}/files/video.mp4", "raw_path": b"",
            "root_path": "", "query_string": b"",
            "headers": [
                (b"host", b"jupiter"), (b"x-content-sha256", digest.hexdigest().encode()),
            ],
            "client": (VENUS_IP, 5555), "server": ("127.0.0.1", 8100),
        }
        await app(scope, receive, send)

    tracemalloc.start()
    try:
        asyncio.run(drive())
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert sent[0]["status"] == 204
    assert (config.clips_dir / "venus" / f"{RID}.incoming" / "video.mp4").stat().st_size == len(chunk) * count
    assert peak < 16 * 1024 * 1024, f"peak {peak / 1e6:.1f} MB: the body was buffered"
