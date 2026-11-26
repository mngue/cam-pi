import json
import os
from datetime import datetime, timedelta

import httpx
import pytest

from catcam.archive.client import NodeClient
from catcam.archive.config import ArchiveConfig, GIB
from catcam.archive.index import ArchiveIndex
from catcam.archive.layout import META_NAME, index_row, meta
from catcam.archive.maintain import STALE_INCOMING_SECONDS, maintain_camera, upload_problem
from tests.archive_fakes import FakeNode, fake_bytes

NOW = datetime(2026, 10, 27, 12, 0, 0, tzinfo=FakeNode().tz)
CAMERA = {"id": "venus", "name": "Venus", "url": "http://fake"}


@pytest.fixture
def env(tmp_path):
    config = ArchiveConfig(
        data_dir=tmp_path,
        clips_dir=tmp_path / "clips",
        max_age_days=30,
        max_bytes=100 * GIB,
        min_free_bytes=0,
        alert_after_hours=6,
        ntfy_topic="",
    )
    with ArchiveIndex(config.db_path) as index:
        yield config, index


def run(env, node, **kwargs):
    config, index = env
    kwargs.setdefault("now", NOW)
    return maintain_camera(CAMERA, NodeClient("http://fake", node.client()), index, config, **kwargs)


def stored_clip(config, rid, **row):
    """A clip folder as ingest leaves it: files, then meta.json."""
    d = config.clips_dir / "venus" / rid
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(fake_bytes(f"{rid}:video", 100))
    when = datetime.strptime(rid, "%Y-%m-%d_%H-%M-%S").replace(tzinfo=NOW.tzinfo)
    payload = {"id": rid, "timestamp": when.isoformat(), "analyzed": False, "saved": False, **row}
    (d / META_NAME).write_text(json.dumps(meta("venus", payload, NOW.isoformat())))
    return d


def test_reconcile_cleans_leftovers_reindexes_complete_and_deletes_incomplete(env):
    config, index = env
    camera_dir = config.clips_dir / "venus"
    # A half-copied clip from the old pull.
    (camera_dir / "2026-10-27_09-00-00.tmp").mkdir(parents=True)
    # A complete clip the index lost (kill between rename and index write).
    complete = stored_clip(config, "2026-10-27_08-00-00", has_cat=True, analyzed=True)
    # An incomplete clip with no meta.json.
    incomplete = camera_dir / "2026-10-27_07-00-00"
    incomplete.mkdir()
    (incomplete / "video.mp4").write_bytes(b"y")
    # Something that isn't a clip at all.
    (camera_dir / "notes.txt").write_text("leave me")

    result = run(env, FakeNode())

    assert result.reconciled == 1
    assert not (camera_dir / "2026-10-27_09-00-00.tmp").exists()
    row = index.get("venus", "2026-10-27_08-00-00")
    assert row["has_cat"] is True
    assert row["size"] == 100 + len((complete / META_NAME).read_bytes())
    assert not incomplete.exists()
    assert (camera_dir / "notes.txt").exists()


def test_reconcile_never_revives_a_deleted_clip(env):
    config, index = env
    rid = "2026-10-27_08-00-00"
    d = stored_clip(config, rid)
    row = index_row("venus", json.loads((d / META_NAME).read_text()), size=1, archived_at="a", seen_at="a")
    assert index.insert_unless_pruned(row)
    index.prune("venus", rid, reason="user", at=NOW.isoformat())

    result = run(env, FakeNode())

    assert result.reconciled == 0
    assert not d.exists()
    assert index.get("venus", rid) is None
    assert index.is_pruned("venus", rid)


def test_reconcile_leaves_a_fresh_upload_and_removes_an_abandoned_one(env):
    config, _ = env
    camera_dir = config.clips_dir / "venus"
    fresh = camera_dir / "2026-10-27_11-59-00.incoming"
    stale = camera_dir / "2026-10-27_09-00-00.incoming"
    for d in (fresh, stale):
        d.mkdir(parents=True)
        (d / "video.mp4.ab12.part").write_bytes(b"partial")
    now = 1_000_000.0
    os.utime(stale, (now - STALE_INCOMING_SECONDS - 60,) * 2)
    os.utime(fresh, (now - 60,) * 2)

    result = run(env, FakeNode(), clock=lambda: now)

    assert fresh.exists()
    assert not stale.exists()
    assert result.removed == 1


def test_reconcile_rejects_a_meta_whose_id_differs_from_the_directory(env):
    config, index = env
    d = config.clips_dir / "venus" / "2026-10-27_08-00-00"
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(b"v")
    (d / META_NAME).write_text(json.dumps({"id": "2026-10-27_09-00-00", "timestamp": "2026-10-27T08:00:00-05:00"}))

    result = run(env, FakeNode())

    assert result.reconciled == 0
    assert not d.exists()
    assert index.ids("venus") == set()


def test_reconcile_keeps_who_analyzed_a_clip(env):
    config, index = env
    rid = "2026-10-27_08-00-00"
    stored_clip(config, rid, analyzed=True, has_cat=True, analyzed_at="j", analyzed_by="jupiter")

    run(env, FakeNode())

    row = index.get("venus", rid)
    assert row["analyzed_by"] == "jupiter" and row["analyzed_at"] == "j" and row["has_cat"] is True


def test_maintain_asks_the_node_for_status_only(env):
    node = FakeNode()
    node.add(NOW - timedelta(minutes=5))

    result = run(env, node)

    assert node.requests == ["/status"]
    assert result.error is None
    assert result.pending == 0
    assert env[1].ids("venus") == set()


def test_a_healthy_camera_records_a_success(env):
    _, index = env
    run(env, FakeNode())
    state = index.conn.execute("SELECT * FROM sync_state WHERE camera_id = 'venus'").fetchone()
    assert state["last_success_at"] == NOW.isoformat(timespec="seconds")
    assert state["failing_since"] is None


@pytest.mark.parametrize(
    "upload, expected",
    [
        (None, "upload is not enabled"),
        ({"enabled": False}, "upload is not enabled"),
        ({"enabled": True, "pending": 0, "last_error": "forbidden"}, "refused the camera's address"),
        ({"enabled": True, "pending": 3, "last_success_at": None}, "3 clip(s) waiting to upload, last success never"),
        (
            {"enabled": True, "pending": 3, "last_success_at": (NOW - timedelta(hours=2)).isoformat()},
            "3 clip(s) waiting to upload",
        ),
    ],
)
def test_upload_problems_record_a_failure(env, upload, expected):
    _, index = env
    node = FakeNode()
    node.upload = upload

    result = run(env, node)

    assert expected in result.error
    state = index.conn.execute("SELECT * FROM sync_state WHERE camera_id = 'venus'").fetchone()
    assert expected in state["last_error"]
    assert state["failing_since"] == NOW.isoformat(timespec="seconds")


def test_a_recent_success_with_a_queue_is_healthy():
    status = {"upload": {"enabled": True, "pending": 40, "last_success_at": (NOW - timedelta(minutes=5)).isoformat()}}
    assert upload_problem(status, NOW) is None


def test_an_offline_camera_records_a_failure_and_still_reconciles(env):
    config, index = env
    stored_clip(config, "2026-10-27_08-00-00")
    node = FakeNode()
    node.offline = True

    result = run(env, node)

    assert result.reconciled == 1
    assert result.error.startswith("camera unreachable")


def test_a_non_json_status_is_a_failure_not_a_crash(env):
    def handle(request):
        return httpx.Response(200, text="<html>")

    client = NodeClient("http://fake", httpx.Client(transport=httpx.MockTransport(handle)))
    config, index = env
    result = maintain_camera(CAMERA, client, index, config, now=NOW)
    assert result.error.startswith("camera unreachable")


def test_a_naive_last_success_does_not_crash_maintain(env):
    """Review regression: the worker used to report naive Pi-local time and
    maintain subtracted it from an aware clock, a TypeError every run. With
    no offset its age is unknowable (jupiter is UTC, the Pis New York), so
    it is not called a stall."""
    node = FakeNode()
    node.upload = {"enabled": True, "pending": 4,
                   "last_success_at": (NOW - timedelta(hours=2)).replace(tzinfo=None).isoformat()}
    assert run(env, node).error is None


def test_a_garbled_upload_block_is_a_failure_not_a_crash(env):
    node = FakeNode()
    node.upload = {"enabled": True, "pending": 2, "last_success_at": 12345}
    assert "waiting to upload" in run(env, node).error
