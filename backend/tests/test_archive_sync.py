import json
from datetime import datetime, timedelta

import pytest

from catcam.archive.client import NodeClient
from catcam.archive.config import ArchiveConfig, GIB
from catcam.archive.index import ArchiveIndex
from catcam.archive.sync import META_NAME, STATUS_RECHECK_SECONDS, sync_camera
from tests.archive_fakes import FakeNode, fake_bytes

NOW = datetime(2026, 10, 27, 12, 0, 0, tzinfo=FakeNode().tz)
CAMERA = {"id": "venus", "name": "Venus", "url": "http://fake"}


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


@pytest.fixture
def env(tmp_path):
    config = ArchiveConfig(
        data_dir=tmp_path,
        clips_dir=tmp_path / "clips",
        max_age_days=30,
        max_bytes=100 * GIB,
        min_free_bytes=0,
        analysis_grace_seconds=900,
        page_size=5,
        alert_after_hours=6,
        ntfy_topic="",
    )
    with ArchiveIndex(config.db_path) as index:
        yield config, index


def run(env, node, **kwargs):
    config, index = env
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("disk_free", lambda p: 10**12)
    return sync_camera(CAMERA, NodeClient("http://fake", node.client()), index, config, **kwargs)


def clip_dir(env, rid):
    return env[0].clips_dir / "venus" / rid


def test_copies_clips_newest_first_with_all_their_files(env):
    node = FakeNode()
    older = node.add(NOW - timedelta(hours=2), has_cat=True, frames=2)
    newer = node.add(NOW - timedelta(hours=1), frames=0)

    result = run(env, node)

    assert result.copied == 2 and result.error is None
    for rid in (older, newer):
        d = clip_dir(env, rid)
        assert d.joinpath("video.mp4").read_bytes() == node.files[rid]["video.mp4"]
        assert d.joinpath("thumbnail_sm.jpg").exists()
        meta = json.loads(d.joinpath(META_NAME).read_text())
        assert meta["camera_id"] == "venus" and meta["id"] == rid and "archived_at" in meta
        assert env[1].get("venus", rid)["size"] == sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
    assert clip_dir(env, older).joinpath("frames", "00000.jpg").exists()
    assert clip_dir(env, older).joinpath("frames", "00007.jpg").exists()
    assert json.loads(clip_dir(env, older).joinpath("detections.json").read_text())["has_cat"] is True
    assert not clip_dir(env, newer).joinpath("frames").exists()
    # Newest first: the video for `newer` was requested before `older`'s.
    videos = [r for r in node.requests if r in (f"/recordings/{older}", f"/recordings/{newer}")]
    assert videos == [f"/recordings/{newer}", f"/recordings/{older}"]
    assert env[1].sync_state("venus")["last_success_at"] is not None


def test_second_run_copies_nothing_and_refreshes_flags(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1))
    run(env, node)
    node.rows[rid]["saved"] = True
    later = NOW + timedelta(minutes=10)

    result = run(env, node, now=later)

    assert result.copied == 0
    stored = env[1].get("venus", rid)
    assert stored["saved"] is True
    assert stored["last_seen_at"] == later.isoformat(timespec="seconds")


def test_saved_flag_freezes_once_the_node_forgets_the_clip(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1), saved=True)
    run(env, node)
    node.delete(rid)

    run(env, node, now=NOW + timedelta(minutes=10))

    stored = env[1].get("venus", rid)
    assert stored["saved"] is True
    assert stored["last_seen_at"] == NOW.isoformat(timespec="seconds")
    assert clip_dir(env, rid).exists()


def test_young_unanalyzed_clip_waits_then_is_copied_then_refreshed(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(minutes=5), analyzed=False)
    assert run(env, node).copied == 0

    old_enough = NOW + timedelta(minutes=20)
    assert run(env, node, now=old_enough).copied == 1
    assert env[1].get("venus", rid)["analyzed"] is False
    assert not clip_dir(env, rid).joinpath("detections.json").exists()
    trigger_thumb = clip_dir(env, rid).joinpath("thumbnail_sm.jpg").read_bytes()

    node.analyze(rid, has_cat=True, frames=1)
    result = run(env, node, now=old_enough + timedelta(minutes=10))

    assert result.refreshed == 1 and result.copied == 0
    stored = env[1].get("venus", rid)
    assert stored["analyzed"] is True and stored["has_cat"] is True
    d = clip_dir(env, rid)
    assert d.joinpath("detections.json").exists()
    assert d.joinpath("frames", "00000.jpg").exists()
    assert d.joinpath("thumbnail_sm.jpg").read_bytes() == fake_bytes(f"{rid}:promoted", 320)
    assert d.joinpath("thumbnail_sm.jpg").read_bytes() != trigger_thumb
    assert json.loads(d.joinpath(META_NAME).read_text())["analyzed"] is True


def test_inference_off_node_copies_after_the_grace_period(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=3), analyzed=False)

    assert run(env, node).copied == 1


def test_out_of_window_clips_are_skipped_unless_saved(env):
    node = FakeNode()
    old = node.add(NOW - timedelta(days=40))
    old_saved = node.add(NOW - timedelta(days=45), saved=True)
    recent = node.add(NOW - timedelta(days=2))

    result = run(env, node)

    assert result.copied == 2
    assert env[1].ids("venus") == {old_saved, recent}
    assert not clip_dir(env, old).exists()


def test_listing_stops_at_the_window_edge(env):
    node = FakeNode()
    for day in range(60):
        node.add(NOW - timedelta(days=day, minutes=1))
    saved = node.add(NOW - timedelta(days=59, hours=1), saved=True)

    result = run(env, node)

    assert result.copied == 31  # days 0..29 inside the window, plus the old saved one
    assert saved in env[1].ids("venus")
    listing = [r for r in node.requests if r.startswith("/recordings?")]
    window_pages = [r for r in listing if "saved=" not in r]
    assert len(window_pages) == 7  # 31 rows at page_size 5: the 7th page crosses the edge
    assert len([r for r in listing if "saved=true" in r]) == 1


def test_pruned_clip_is_not_copied_again_unless_now_saved(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1))
    run(env, node)
    env[1].prune("venus", rid, reason="size", at=NOW.isoformat())
    __import__("shutil").rmtree(clip_dir(env, rid))

    assert run(env, node, now=NOW + timedelta(minutes=10)).copied == 0
    assert not clip_dir(env, rid).exists()

    node.rows[rid]["saved"] = True
    assert run(env, node, now=NOW + timedelta(minutes=20)).copied == 1
    assert not env[1].is_pruned("venus", rid)


def test_a_404_mid_run_is_skipped_and_the_run_continues(env):
    node = FakeNode()
    gone = node.add(NOW - timedelta(hours=2))
    kept = node.add(NOW - timedelta(hours=1))
    original_handle = node.handle

    def handle(request):
        # The node deletes `gone` after the listing but before its download.
        if request.url.path == f"/recordings/{gone}":
            node.delete(gone)
        return original_handle(request)

    node.handle = handle
    import httpx

    client = NodeClient("http://fake", httpx.Client(transport=httpx.MockTransport(handle), base_url="http://fake"))
    config, index = env
    result = sync_camera(CAMERA, client, index, config, now=NOW, disk_free=lambda p: 10**12)

    assert result.error is None
    assert result.copied == 1 and result.skipped == 1
    assert index.ids("venus") == {kept}
    assert not clip_dir(env, gone).exists()
    assert not clip_dir(env, gone + ".tmp").exists()


def test_viewer_at_start_skips_downloads_but_still_refreshes_flags(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=2))
    run(env, node)
    node.rows[rid]["saved"] = True
    node.add(NOW - timedelta(hours=1))
    node.viewer_count = 1
    node.mode = "recording"

    result = run(env, node, now=NOW + timedelta(minutes=10))

    assert result.paused is True and result.copied == 0 and result.error is None
    assert env[1].get("venus", rid)["saved"] is True
    assert env[1].ids("venus") == {rid}
    assert env[1].sync_state("venus")["consecutive_failures"] == 0


def test_viewer_appearing_mid_run_stops_after_the_recheck_interval(env):
    node = FakeNode()
    for hour in range(6):
        node.add(NOW - timedelta(hours=hour + 1))
    clock = FakeClock()
    original_handle = node.handle
    copies = {"n": 0}

    def handle(request):
        if request.url.path.startswith("/recordings/") and request.url.path.count("/") == 2:
            copies["n"] += 1
            clock.advance(STATUS_RECHECK_SECONDS / 2 + 1)  # each clip takes ~8.5 s
            if copies["n"] == 2:
                node.viewer_count = 1
        return original_handle(request)

    node.handle = handle
    import httpx

    client = NodeClient("http://fake", httpx.Client(transport=httpx.MockTransport(handle), base_url="http://fake"))
    config, index = env
    result = sync_camera(CAMERA, client, index, config, now=NOW, clock=clock, disk_free=lambda p: 10**12)

    assert result.paused is True
    # Status at t=0. Clip 1 advances the clock to 8.5 s, clip 2 to 17 s and
    # brings the viewer. The re-check before clip 3 (17 s > 15 s) sees the
    # viewer and stops: two copied, not six.
    assert result.copied == 2
    assert len([r for r in node.requests if r == "/status"]) == 2


def test_offline_node_records_a_failure_and_returns(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=1))
    node.offline = True

    result = run(env, node)

    assert result.error and "ConnectError" in result.error
    assert result.copied == 0
    assert env[1].sync_state("venus")["consecutive_failures"] == 1
    assert not env[0].clips_dir.joinpath("venus").exists()


def test_short_download_leaves_no_clip_and_is_retried_next_run(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1))
    node.truncate.add(f"/recordings/{rid}")

    result = run(env, node)

    assert result.error and "ShortDownload" in result.error
    assert env[1].ids("venus") == set()
    assert not clip_dir(env, rid).exists()
    assert not clip_dir(env, rid + ".tmp").exists()

    node.truncate.clear()
    assert run(env, node, now=NOW + timedelta(minutes=10)).copied == 1


def test_reconcile_cleans_tmp_reindexes_complete_and_deletes_incomplete(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1))
    run(env, node)
    config, index = env
    camera_dir = config.clips_dir / "venus"

    # A killed copy: a .tmp left behind.
    (camera_dir / "2026-10-27_09-00-00.tmp").mkdir()
    (camera_dir / "2026-10-27_09-00-00.tmp" / "video.mp4").write_bytes(b"x")
    # A complete clip the index lost (kill between rename and index write).
    complete = camera_dir / "2026-10-27_08-00-00"
    complete.mkdir()
    (complete / "video.mp4").write_bytes(fake_bytes("c", 100))
    (complete / META_NAME).write_text(json.dumps({
        "id": "2026-10-27_08-00-00", "timestamp": "2026-10-27T08:00:00-05:00",
        "size": 100, "analyzed": True, "has_cat": True, "has_human": False, "saved": False,
        "archived_at": "2026-10-27T09:00:00-05:00",
    }))
    # An incomplete clip with no meta.json.
    incomplete = camera_dir / "2026-10-27_07-00-00"
    incomplete.mkdir()
    (incomplete / "video.mp4").write_bytes(b"y")
    # A tombstoned clip whose directory survived.
    index.prune("venus", rid, reason="age", at=NOW.isoformat())
    # Something that isn't a clip at all.
    (camera_dir / "notes.txt").write_text("leave me")

    result = run(env, node, now=NOW + timedelta(minutes=10))

    assert result.reconciled == 1
    assert not (camera_dir / "2026-10-27_09-00-00.tmp").exists()
    assert index.get("venus", "2026-10-27_08-00-00")["has_cat"] is True
    assert index.get("venus", "2026-10-27_08-00-00")["size"] == 100 + len((complete / META_NAME).read_bytes())
    assert not incomplete.exists()
    assert (camera_dir / "notes.txt").exists()
    # The tombstoned clip's directory is gone, and since the node still lists
    # it unsaved it wasn't copied back.
    assert not clip_dir(env, rid).exists()
    assert result.copied == 0


def test_limit_caps_copies(env):
    node = FakeNode()
    for hour in range(5):
        node.add(NOW - timedelta(hours=hour + 1))

    assert run(env, node, limit=2).copied == 2
    assert len(env[1].ids("venus")) == 2


def test_dry_run_reports_and_writes_nothing(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=1))
    node.add(NOW - timedelta(hours=2), analyzed=False)

    result = run(env, node, dry_run=True)

    assert result.copied == 2
    assert [p["action"] for p in result.planned] == ["copy", "copy"]
    assert result.bytes > 0
    assert not env[0].clips_dir.exists()
    assert env[1].ids("venus") == set()
    assert env[1].sync_state("venus") is None
    assert not any(r.startswith("/recordings/2026") for r in node.requests)


def test_disk_low_stops_the_run(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=1))
    config, index = env
    low = ArchiveConfig(**{**config.__dict__, "min_free_bytes": 1024})

    result = sync_camera(CAMERA, NodeClient("http://fake", node.client()), index, low, now=NOW, disk_free=lambda p: 512)

    assert result.disk_low is True and result.copied == 0
    assert index.ids("venus") == set()


def test_odd_ids_from_the_node_are_refused(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1))
    node.rows["../../etc"] = dict(node.rows[rid], id="../../etc")

    result = run(env, node)

    assert result.copied == 1
    assert env[1].ids("venus") == {rid}


# -- regressions from the review ------------------------------------------


def test_paused_run_does_not_hide_a_pending_analysis_refresh(env):
    """Mirroring the node's analyzed=1 onto the row while paused used to make
    the next run think the detections were already fetched."""
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    assert run(env, node).copied == 1

    node.analyze(rid, has_cat=True, frames=1)
    node.viewer_count = 1
    assert run(env, node, now=NOW + timedelta(minutes=10)).paused is True
    assert env[1].get("venus", rid)["analyzed"] is False

    node.viewer_count = 0
    result = run(env, node, now=NOW + timedelta(minutes=20))

    assert result.refreshed == 1
    assert env[1].get("venus", rid)["analyzed"] is True
    assert env[1].get("venus", rid)["has_cat"] is True
    assert clip_dir(env, rid).joinpath("detections.json").exists()


def test_failed_refresh_is_retried_next_run(env):
    node = FakeNode()
    first = node.add(NOW - timedelta(hours=3), analyzed=False)
    second = node.add(NOW - timedelta(hours=4), analyzed=False)
    run(env, node)
    node.analyze(first, frames=1)
    node.analyze(second, frames=1)
    node.truncate.add(f"/recordings/{first}/frames/00000.jpg")

    bad = run(env, node, now=NOW + timedelta(minutes=10))
    assert bad.error and "ShortDownload" in bad.error

    # The failing run may have refreshed `second` before `first` broke; what
    # matters is that nothing is marked analyzed without its detections, and
    # the retry completes the rest.
    assert not (env[1].get("venus", first)["analyzed"] and not clip_dir(env, first).joinpath("detections.json").exists())

    node.truncate.clear()
    good = run(env, node, now=NOW + timedelta(minutes=20))
    assert good.error is None
    assert env[1].get("venus", first)["analyzed"] and env[1].get("venus", second)["analyzed"]
    assert clip_dir(env, first).joinpath("detections.json").exists()
    assert clip_dir(env, second).joinpath("detections.json").exists()


def test_bad_frame_name_skips_that_clip_only(env):
    node = FakeNode()
    bad = node.add(NOW - timedelta(hours=1), frames=1)
    good = node.add(NOW - timedelta(hours=2), frames=1)
    node.detections[bad]["frames"][0]["thumbnail"] = ".."

    result = run(env, node)

    assert result.error is None
    assert result.copied == 1 and result.skipped == 1
    assert env[1].ids("venus") == {good}
    assert not clip_dir(env, bad).exists()
    assert not clip_dir(env, bad + ".tmp").exists()
    assert env[1].sync_state("venus")["last_success_at"] is not None


def test_malformed_node_rows_do_not_abort_the_camera(env):
    node = FakeNode()
    good = node.add(NOW - timedelta(hours=1))
    node.rows["2026-10-27_08-00-00"] = {"id": "2026-10-27_08-00-00", "timestamp": None, "saved": False, "analyzed": True}
    node.rows["bogus"] = "not even a row"

    result = run(env, node)

    assert result.error is None
    assert env[1].ids("venus") == {good}


def test_an_unexpected_exception_is_recorded_as_a_camera_failure(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=1))
    node.detections_broken = True
    original = node.handle

    def handle(request):
        if request.url.path == "/status":
            return __import__("httpx").Response(200, json={"viewer_count": None, "mode": None})
        if request.url.path.endswith("/detections"):
            return __import__("httpx").Response(200, json={"frames": "nope"})
        return original(request)

    node.handle = handle
    import httpx

    client = NodeClient("http://fake", httpx.Client(transport=httpx.MockTransport(handle), base_url="http://fake"))
    config, index = env
    result = sync_camera(CAMERA, client, index, config, now=NOW, disk_free=lambda p: 10**12)

    # viewer_count: None is treated as 0; the junk detections payload skips
    # that one clip; the camera itself still succeeds.
    assert result.error is None and result.skipped == 1
    assert index.sync_state("venus")["last_success_at"] is not None


def test_disk_low_records_a_failure_so_alerts_can_fire(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=1))
    config, index = env
    low = ArchiveConfig(**{**config.__dict__, "min_free_bytes": 1024})

    sync_camera(CAMERA, NodeClient("http://fake", node.client()), index, low, now=NOW, disk_free=lambda p: 512)

    state = index.sync_state("venus")
    assert state["consecutive_failures"] == 1 and "MB free" in state["last_error"]


def test_reconcile_rejects_a_meta_whose_id_differs_from_the_directory(env):
    node = FakeNode()
    run(env, node)
    config, index = env
    d = config.clips_dir / "venus" / "2026-10-27_08-00-00"
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(b"v")
    (d / META_NAME).write_text(json.dumps({"id": "2026-10-27_09-00-00", "timestamp": "2026-10-27T08:00:00-05:00",
                                           "size": 1, "analyzed": True, "has_cat": False, "has_human": False, "saved": False}))

    result = run(env, node, now=NOW + timedelta(minutes=10))

    assert result.reconciled == 0
    assert not d.exists()
    assert index.ids("venus") == set()


def test_sync_does_not_overwrite_a_server_saved_flag(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1))
    run(env, node)
    env[1].set_saved("venus", rid, True)

    run(env, node, now=NOW + timedelta(minutes=10))  # the Pi still says unsaved

    assert env[1].get("venus", rid)["saved"] is True


def test_paused_run_still_reports_what_is_held(env):
    node = FakeNode()
    node.add(NOW - timedelta(hours=1))
    node.add(NOW - timedelta(hours=2))
    run(env, node)
    node.viewer_count = 1

    result = run(env, node, now=NOW + timedelta(minutes=10))

    assert result.paused is True
    assert result.held == 2


# -- phase 3: detection in the sync ----------------------------------------


class _Outcome:
    def __init__(self, has_cat):
        self.has_cat = has_cat


def test_copied_unanalyzed_clips_are_analyzed_in_the_same_run(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=1), analyzed=False)
    seen = []

    def analyzer(clip_dir, camera_id, clip_id):
        seen.append((camera_id, clip_id, clip_dir.name))
        env[1].record_analysis(camera_id, clip_id, has_cat=True, has_human=False,
                               analyzed_at="x", analyzed_by="jupiter", frames=[])
        return _Outcome(True)

    config, index = env
    grace0 = ArchiveConfig(**{**config.__dict__, "analysis_grace_seconds": 0})
    result = sync_camera(CAMERA, NodeClient("http://fake", node.client()), index, grace0,
                         now=NOW, disk_free=lambda p: 10**12, analyzer=analyzer)

    assert result.copied == 1 and result.analyzed == 1
    assert seen == [("venus", rid, rid)]
    assert result.cats == [rid]
    assert index.get("venus", rid)["analyzed_by"] == "jupiter"


def test_analysis_runs_even_when_a_viewer_paused_downloads(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    run(env, node)  # copied unanalyzed (past the grace period)
    assert env[1].get("venus", rid)["analyzed"] is False
    node.viewer_count = 1
    calls = []

    def analyzer(clip_dir, camera_id, clip_id):
        calls.append(clip_id)
        env[1].record_analysis(camera_id, clip_id, has_cat=False, has_human=False,
                               analyzed_at="x", analyzed_by="jupiter", frames=[])
        return _Outcome(False)

    result = run(env, node, now=NOW + timedelta(minutes=10), analyzer=analyzer)

    assert result.paused is True and result.analyzed == 1 and calls == [rid]


def test_node_refresh_does_not_overwrite_a_jupiter_analysis(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    run(env, node)
    env[1].record_analysis("venus", rid, has_cat=True, has_human=False,
                           analyzed_at="j", analyzed_by="jupiter", frames=[])
    node.analyze(rid, has_cat=False, has_human=True, frames=1)

    result = run(env, node, now=NOW + timedelta(minutes=10))

    assert result.refreshed == 0
    row = env[1].get("venus", rid)
    assert row["has_cat"] is True and row["has_human"] is False and row["analyzed_by"] == "jupiter"
    assert not clip_dir(env, rid).joinpath("frames").exists()


def test_analysis_batch_bounds_a_backlog(env):
    node = FakeNode()
    for hour in range(5):
        node.add(NOW - timedelta(hours=hour + 3), analyzed=False)
    run(env, node)
    config, index = env
    small = ArchiveConfig(**{**config.__dict__, "analysis_batch": 2})
    calls = []

    def analyzer(clip_dir, camera_id, clip_id):
        calls.append(clip_id)
        index.record_analysis(camera_id, clip_id, has_cat=False, has_human=False,
                              analyzed_at="x", analyzed_by="jupiter", frames=[])
        return _Outcome(False)

    result = sync_camera(CAMERA, NodeClient("http://fake", node.client()), index, small,
                         now=NOW + timedelta(minutes=10), disk_free=lambda p: 10**12, analyzer=analyzer)

    assert result.analyzed == 2 and len(calls) == 2
    assert calls == sorted(calls)  # oldest first
    assert index.pending_count() == 3


# -- regressions from the phase 3 review --------------------------------------


def _recording_analyzer(index, *, has_cat=False, raise_for: set | None = None):
    def analyzer(clip_dir, camera_id, clip_id):
        if raise_for and clip_id in raise_for:
            raise OSError("no space left on device")
        index.record_analysis(camera_id, clip_id, has_cat=has_cat, has_human=False,
                              analyzed_at="x", analyzed_by="jupiter", frames=[])
        return _Outcome(has_cat)
    return analyzer


def test_analyzer_exception_during_a_viewer_pause_does_not_escape(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    run(env, node)
    node.viewer_count = 1

    result = run(env, node, now=NOW + timedelta(minutes=10), analyzer=_recording_analyzer(env[1], raise_for={rid}))

    assert result.paused is True and result.analysis_errors == 1 and result.analyzed == 0
    assert env[1].get("venus", rid)["analyzed"] is False  # left for the next run


def test_analyzer_exception_is_not_a_camera_sync_failure(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    run(env, node)

    result = run(env, node, now=NOW + timedelta(minutes=10), analyzer=_recording_analyzer(env[1], raise_for={rid}))

    assert result.error is None and result.analysis_errors == 1
    state = env[1].sync_state("venus")
    assert state["consecutive_failures"] == 0 and state["last_success_at"] is not None


def test_offline_node_still_gets_its_backlog_analyzed(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    run(env, node)
    node.offline = True

    result = run(env, node, now=NOW + timedelta(minutes=10), analyzer=_recording_analyzer(env[1]))

    assert result.error and "ConnectError" in result.error
    assert result.analyzed == 1
    assert env[1].get("venus", rid)["analyzed_by"] == "jupiter"


def test_this_runs_copies_are_analyzed_before_the_backlog(env):
    node = FakeNode()
    for hour in range(3):
        node.add(NOW - timedelta(hours=hour + 3), analyzed=False)
    run(env, node)  # 3 unanalyzed in the backlog
    fresh = node.add(NOW - timedelta(hours=1), analyzed=False)
    config, index = env
    small = ArchiveConfig(**{**config.__dict__, "analysis_batch": 1})
    order = []

    def analyzer(clip_dir, camera_id, clip_id):
        order.append(clip_id)
        index.record_analysis(camera_id, clip_id, has_cat=False, has_human=False, analyzed_at="x", analyzed_by="jupiter", frames=[])
        return _Outcome(False)

    result = sync_camera(CAMERA, NodeClient("http://fake", node.client()), index, small,
                         now=NOW + timedelta(minutes=10), disk_free=lambda p: 10**12, analyzer=analyzer)

    assert result.copied == 1
    assert order[0] == fresh  # the fresh copy, not the oldest backlog clip
    assert len(order) == 2  # plus one of the backlog (batch = 1)


def test_reconcile_keeps_who_analyzed_a_clip(env):
    node = FakeNode()
    rid = node.add(NOW - timedelta(hours=3), analyzed=False)
    run(env, node)
    config, index = env
    index.record_analysis("venus", rid, has_cat=True, has_human=False, analyzed_at="j", analyzed_by="jupiter", frames=[])
    d = clip_dir(env, rid)
    meta = json.loads((d / META_NAME).read_text())
    meta.update(analyzed=True, has_cat=True, analyzed_at="j", analyzed_by="jupiter")
    (d / META_NAME).write_text(json.dumps(meta))
    # Lose the row, as a kill between rename and index write would.
    index.conn.execute("DELETE FROM recordings WHERE id = ?", (rid,))

    result = run(env, node, now=NOW + timedelta(minutes=10))

    assert result.reconciled == 1
    row = index.get("venus", rid)
    assert row["analyzed_by"] == "jupiter" and row["analyzed_at"] == "j" and row["has_cat"] is True
