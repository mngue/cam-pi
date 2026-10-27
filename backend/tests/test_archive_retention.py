from datetime import datetime, timedelta, timezone

import pytest

from catcam.archive import retention
from catcam.archive.config import ArchiveConfig, GIB
from catcam.archive.index import ArchiveIndex, epoch

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 10, 27, 12, 0, 0, tzinfo=TZ)


@pytest.fixture
def env(tmp_path):
    config = ArchiveConfig(
        data_dir=tmp_path,
        clips_dir=tmp_path / "clips",
        max_age_days=30,
        max_bytes=100 * GIB,
        min_free_bytes=0,
        analysis_grace_seconds=900,
        page_size=200,
        alert_after_hours=6,
        ntfy_topic="",
    )
    with ArchiveIndex(config.db_path) as index:
        yield config, index


def add(env, camera_id, when, *, size=1000, saved=False):
    config, index = env
    rid = when.strftime("%Y-%m-%d_%H-%M-%S")
    timestamp = when.isoformat(timespec="seconds")
    d = config.clips_dir / camera_id / rid
    d.mkdir(parents=True)
    (d / "video.mp4").write_bytes(b"v" * size)
    (d / "meta.json").write_text("{}")
    index.upsert({
        "camera_id": camera_id, "id": rid, "ts": epoch(timestamp), "timestamp": timestamp,
        "size": size, "analyzed": True, "has_cat": False, "has_human": False, "saved": saved,
        "archived_at": timestamp, "last_seen_at": timestamp,
    })
    return rid


def with_cap(config, **overrides):
    return ArchiveConfig(**{**config.__dict__, **overrides})


def test_age_pruning_removes_old_unsaved_and_keeps_saved(env):
    config, index = env
    old = add(env, "venus", NOW - timedelta(days=31))
    old_saved = add(env, "venus", NOW - timedelta(days=40), saved=True)
    recent = add(env, "pi4cam", NOW - timedelta(days=29))

    freed = retention.enforce(index, config, now=NOW, disk_free=lambda p: 10**12)

    assert freed == 1000
    assert index.ids("venus") == {old_saved}
    assert index.ids("pi4cam") == {recent}
    assert index.is_pruned("venus", old)
    assert index.conn.execute("SELECT reason FROM pruned").fetchone()[0] == "age"
    assert not (config.clips_dir / "venus" / old).exists()
    assert (config.clips_dir / "venus" / old_saved).exists()


def test_size_cap_prunes_oldest_first_across_cameras(env):
    config, index = env
    a = add(env, "venus", NOW - timedelta(days=3), size=400)
    b = add(env, "pi4cam", NOW - timedelta(days=2), size=400)
    c = add(env, "venus", NOW - timedelta(days=1), size=400)
    capped = with_cap(config, max_bytes=900)

    freed = retention.enforce(index, capped, now=NOW, disk_free=lambda p: 10**12)

    assert freed == 400
    assert not index.get("venus", a)
    assert index.get("pi4cam", b) and index.get("venus", c)
    assert index.conn.execute("SELECT reason FROM pruned").fetchone()[0] == "size"


def test_low_disk_prunes_until_the_floor_is_met(env):
    config, index = env
    for day in range(4):
        add(env, "venus", NOW - timedelta(days=day + 1), size=100)
    floored = with_cap(config, min_free_bytes=250)
    state = {"free": 0}

    def disk_free(path):
        return state["free"]

    # Each prune frees 100 bytes of "disk".
    original_prune = index.prune

    def prune(*a, **k):
        state["free"] += 100
        return original_prune(*a, **k)

    index.prune = prune
    retention.enforce(index, floored, now=NOW, disk_free=disk_free)

    assert len(index.ids("venus")) == 1
    assert state["free"] == 300


def test_only_saved_left_warns_and_stops(env, caplog):
    config, index = env
    add(env, "venus", NOW - timedelta(days=1), size=500, saved=True)
    add(env, "venus", NOW - timedelta(days=2), size=500, saved=True)
    capped = with_cap(config, max_bytes=100)

    with caplog.at_level("WARNING"):
        freed = retention.enforce(index, capped, now=NOW, disk_free=lambda p: 10**12)

    assert freed == 0
    assert len(index.ids("venus")) == 2
    assert "only saved clips remain" in caplog.text


def test_under_the_cap_is_a_no_op(env):
    config, index = env
    rid = add(env, "venus", NOW - timedelta(days=1))

    assert retention.enforce(index, config, now=NOW, disk_free=lambda p: 10**12) == 0
    assert index.get("venus", rid)


def test_dry_run_reports_without_pruning(env):
    config, index = env
    add(env, "venus", NOW - timedelta(days=31), size=700)
    add(env, "venus", NOW - timedelta(days=2), size=500)
    add(env, "venus", NOW - timedelta(days=1), size=500)
    capped = with_cap(config, max_bytes=600)

    freed = retention.enforce(index, capped, now=NOW, disk_free=lambda p: 10**12, dry_run=True)

    # 700 for age, then 500 for size (1000 left > 600 cap, prune one more).
    assert freed == 1200
    assert len(index.ids("venus")) == 3
    assert index.conn.execute("SELECT COUNT(*) FROM pruned").fetchone()[0] == 0


def test_tombstone_is_written_before_the_directory_goes(env, monkeypatch):
    config, index = env
    rid = add(env, "venus", NOW - timedelta(days=31))

    def boom(path, *a, **k):
        raise OSError("disk went away")

    monkeypatch.setattr(retention.shutil, "rmtree", boom)
    with pytest.raises(OSError):
        retention.enforce(index, config, now=NOW, disk_free=lambda p: 10**12)

    # The row is gone and the tombstone exists; the leftover directory is
    # what sync's reconcile deletes on the next run.
    assert index.is_pruned("venus", rid)
    assert (config.clips_dir / "venus" / rid).exists()


# -- regressions from the review ------------------------------------------


def test_low_disk_for_another_reason_prunes_nothing(env, caplog):
    """Free space below the floor by more than every unsaved clip adds up to
    means something else is filling the disk; emptying the archive wouldn't
    help, so it must not happen."""
    config, index = env
    for day in range(5):
        add(env, "venus", NOW - timedelta(days=day + 1), size=100)
    floored = with_cap(config, min_free_bytes=10_000)

    with caplog.at_level("WARNING"):
        freed = retention.enforce(index, floored, now=NOW, disk_free=lambda p: 4000)

    assert freed == 0
    assert len(index.ids("venus")) == 5
    assert "something other than the archive is filling the disk" in caplog.text


def test_dry_run_models_freed_space_and_stops(env):
    config, index = env
    for day in range(5):
        add(env, "venus", NOW - timedelta(days=day + 1), size=100)
    floored = with_cap(config, min_free_bytes=250)

    freed = retention.enforce(index, floored, now=NOW, disk_free=lambda p: 100, dry_run=True)

    # 100 free + two clips of 100 reaches the 250 floor.
    assert freed == 200
    assert len(index.ids("venus")) == 5


def test_a_prune_that_frees_nothing_on_disk_cannot_loop_forever(env):
    """The directory of an old row may already be gone; the modelled free
    space still advances per prune, so the loop terminates."""
    config, index = env
    for day in range(3):
        rid = add(env, "venus", NOW - timedelta(days=day + 1), size=100)
        __import__("shutil").rmtree(config.clips_dir / "venus" / rid)
    floored = with_cap(config, min_free_bytes=250)

    freed = retention.enforce(index, floored, now=NOW, disk_free=lambda p: 100)

    assert freed == 200
    assert len(index.ids("venus")) == 1
