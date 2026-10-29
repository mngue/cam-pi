import fcntl
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from catcam.archive.__main__ import EXIT_CONFIG, EXIT_OK, main
from tests.archive_fakes import FakeNode

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 10, 27, 12, 0, 0, tzinfo=TZ)


class FakeNtfy:
    def __init__(self):
        self.posts = []

    def transport(self):
        def handle(request):
            self.posts.append((request.url.path, request.headers.get("Title"), request.content.decode()))
            return httpx.Response(200)

        return httpx.MockTransport(handle)

    def client(self):
        return httpx.Client(transport=self.transport())


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setenv("CATCAM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("NTFY_TOPIC", "env-topic")
    return tmp_path


def write_config(data: Path, cameras, archive=None, settings=None):
    data.joinpath("config.json").write_text(json.dumps({
        "cameras": cameras,
        "archive": archive if archive is not None else {},
        "settings": settings or {},
    }))


def run(argv, nodes: dict[str, FakeNode], *, now=NOW, ntfy=None, disk_free=None):
    ntfy = ntfy or FakeNtfy()
    return main(
        argv,
        now=now,
        http_for=lambda camera: nodes[camera["id"]].client(),
        ntfy=ntfy.client(),
        disk_free=disk_free or (lambda p: 10**12),
    )


def test_sync_two_nodes_one_offline_exits_zero_and_syncs_the_other(data, caplog):
    venus, office = FakeNode(), FakeNode()
    venus.add(NOW - timedelta(hours=1))
    venus.add(NOW - timedelta(hours=2))
    office.offline = True
    write_config(data, [
        {"id": "venus", "name": "Venus", "url": "http://fake"},
        {"id": "officepi", "name": "Office", "url": "http://fake"},
    ])

    with caplog.at_level("INFO"):
        code = run(["sync"], {"venus": venus, "officepi": office})

    assert code == EXIT_OK
    assert len(list((data / "clips" / "venus").iterdir())) == 2
    assert not (data / "clips" / "officepi").exists()
    assert "officepi: error" in caplog.text
    assert "venus: ok. copied 2" in caplog.text
    assert data.joinpath("archive.db").exists()


def test_dry_run_writes_nothing(data, caplog):
    venus = FakeNode()
    venus.add(NOW - timedelta(hours=1))
    write_config(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])

    with caplog.at_level("INFO"):
        code = run(["sync", "--dry-run"], {"venus": venus})

    assert code == EXIT_OK
    assert not (data / "clips").exists()
    assert "would copy venus/" in caplog.text
    assert "dry run, nothing written" in caplog.text
    assert not data.joinpath("archive.lock").exists()


def test_missing_archive_block_exits_2_and_alerts_once_a_day(data):
    data.joinpath("config.json").write_text(json.dumps({"cameras": [], "settings": {}}))
    ntfy = FakeNtfy()

    assert run(["sync"], {}, ntfy=ntfy) == EXIT_CONFIG
    assert run(["sync"], {}, ntfy=ntfy, now=NOW + timedelta(minutes=10)) == EXIT_CONFIG
    assert run(["sync"], {}, ntfy=ntfy, now=NOW + timedelta(hours=23)) == EXIT_CONFIG
    assert len(ntfy.posts) == 1
    assert ntfy.posts[0][0] == "/env-topic"
    assert 'no "archive" block' in ntfy.posts[0][2]

    assert run(["sync"], {}, ntfy=ntfy, now=NOW + timedelta(hours=25)) == EXIT_CONFIG
    assert len(ntfy.posts) == 2
    assert not data.joinpath("archive.db").exists()


def test_a_held_lock_makes_sync_exit_without_touching_anything(data, caplog):
    venus = FakeNode()
    venus.add(NOW - timedelta(hours=1))
    write_config(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    holder = data.joinpath("archive.lock").open("a+")
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        with caplog.at_level("INFO"):
            code = run(["sync"], {"venus": venus})
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()

    assert code == EXIT_OK
    assert "another sync holds" in caplog.text
    assert not (data / "clips").exists()
    assert venus.requests == []


def test_camera_alert_fires_once_after_the_threshold(data):
    office = FakeNode()
    office.offline = True
    write_config(data, [{"id": "officepi", "name": "Office", "url": "http://fake"}],
                 settings={"ntfy_topic": "settings-topic"})
    ntfy = FakeNtfy()

    for minutes in (0, 10, 20):
        run(["sync"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(minutes=minutes))
    assert ntfy.posts == []

    run(["sync"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(hours=6, minutes=1))
    assert len(ntfy.posts) == 1
    assert ntfy.posts[0][0] == "/settings-topic"
    assert "officepi hasn't synced since" in ntfy.posts[0][2]

    run(["sync"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(hours=12))
    assert len(ntfy.posts) == 1


def test_camera_filter_and_unknown_camera(data):
    venus, pi4 = FakeNode(), FakeNode()
    venus.add(NOW - timedelta(hours=1))
    pi4.add(NOW - timedelta(hours=1))
    write_config(data, [
        {"id": "venus", "name": "Venus", "url": "http://fake"},
        {"id": "pi4cam", "name": "Pi4", "url": "http://fake"},
    ])

    assert run(["sync", "--camera", "pi4cam"], {"venus": venus, "pi4cam": pi4}) == EXIT_OK
    assert (data / "clips" / "pi4cam").exists()
    assert not (data / "clips" / "venus").exists()
    assert run(["sync", "--camera", "nope"], {"venus": venus, "pi4cam": pi4}) == 1


def test_stats_prints_a_table(data, capsys):
    venus = FakeNode()
    venus.add(NOW - timedelta(hours=1), saved=True)
    write_config(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    run(["sync"], {"venus": venus})

    assert run(["stats"], {"venus": venus}) == EXIT_OK
    out = capsys.readouterr().out
    assert "venus" in out
    assert " 1 " in out  # clips and saved columns
    assert "GB free on" in out


def test_main_module_does_not_import_the_camera_stack():
    code = (
        "import sys, catcam.archive.__main__; "
        "print(sorted(m for m in sys.modules if m.startswith(('catcam.camera', 'catcam.state'))))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, check=True,
        cwd=Path(__file__).parent.parent,
    )
    assert result.stdout.strip() == "[]"


# -- regressions from the review ------------------------------------------


def test_removed_camera_stops_alerting(data):
    office = FakeNode()
    office.offline = True
    write_config(data, [{"id": "officepi", "name": "Office", "url": "http://fake"}])
    ntfy = FakeNtfy()
    run(["sync"], {"officepi": office}, ntfy=ntfy)
    run(["sync"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(hours=7))
    assert len(ntfy.posts) == 1

    write_config(data, [])
    run(["sync"], {}, ntfy=ntfy, now=NOW + timedelta(hours=40))
    assert len(ntfy.posts) == 1


def test_junk_alert_state_does_not_break_the_config_error_path(data):
    data.joinpath("config.json").write_text("{not json")
    data.joinpath("alert-state.json").write_text(json.dumps({"config": 5}))

    ntfy = FakeNtfy()
    assert run(["sync"], {}, ntfy=ntfy) == EXIT_CONFIG
    assert len(ntfy.posts) == 1


def test_dry_run_does_not_create_the_index(data):
    venus = FakeNode()
    venus.add(NOW - timedelta(hours=1))
    write_config(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])

    assert run(["sync", "--dry-run"], {"venus": venus}) == EXIT_OK
    assert not data.joinpath("archive.db").exists()


# -- phase 3 -----------------------------------------------------------------


def _write_config_with_topic(data, cameras, topic="t"):
    write_config(data, cameras, archive={"analysis_grace_seconds": 0}, settings={"ntfy_topic": topic})


class _StubDetector:
    """Says every sampled frame has a cat."""

    backend = "stub"

    def __init__(self):
        self.calls = 0

    def detect(self, frame):
        from tests.archive_fakes import detection

        self.calls += 1
        return [detection("cat")]

    def annotate(self, frame, dets):
        return frame


def test_sync_analyzes_fresh_clips_and_notifies_once_per_cooldown(data, tmp_path):
    from tests.archive_fakes import synthetic_clip

    venus = FakeNode()
    # Two cats 2 minutes apart: one notification.
    for mins in (10, 12):
        rid = venus.add(NOW - timedelta(minutes=mins), analyzed=False)
        venus.files[rid]["video.mp4"] = synthetic_clip(tmp_path / f"{rid}.mp4", frames=12).read_bytes()
        venus.rows[rid]["size"] = len(venus.files[rid]["video.mp4"])
    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    ntfy = FakeNtfy()
    stub = _StubDetector()

    code = main(["sync"], now=NOW, http_for=lambda c: venus.client(), ntfy=ntfy.client(),
                disk_free=lambda p: 10**12, detector_factory=lambda cfg: stub)

    assert code == EXIT_OK
    assert stub.calls > 0
    from catcam.archive.index import ArchiveIndex

    with ArchiveIndex(data / "archive.db") as index:
        assert index.pending_count() == 0
        assert all(r["has_cat"] for r in index.page(camera_id="venus")[0])
    cat_posts = [p for p in ntfy.posts if p[1] and p[1].startswith("Cat on")]
    assert len(cat_posts) == 1
    assert "Venus" in cat_posts[0][2]


def test_sync_without_a_model_leaves_clips_unanalyzed(data, tmp_path, caplog):
    venus = FakeNode()
    venus.add(NOW - timedelta(minutes=30), analyzed=False)
    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])

    with caplog.at_level("WARNING"):
        code = main(["sync"], now=NOW, http_for=lambda c: venus.client(), ntfy=FakeNtfy().client(),
                    disk_free=lambda p: 10**12, detector_factory=lambda cfg: None)

    assert code == EXIT_OK
    from catcam.archive.index import ArchiveIndex

    with ArchiveIndex(data / "archive.db") as index:
        assert index.pending_count() == 1


def test_dry_run_builds_no_detector(data):
    venus = FakeNode()
    venus.add(NOW - timedelta(minutes=30), analyzed=False)
    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    built = []

    main(["sync", "--dry-run"], now=NOW, http_for=lambda c: venus.client(), ntfy=FakeNtfy().client(),
         disk_free=lambda p: 10**12, detector_factory=lambda cfg: built.append(1))

    assert built == []


def test_analyze_compare_writes_nothing_and_reports(data, tmp_path, capsys):
    from catcam.archive.index import ArchiveIndex, epoch
    from tests.archive_fakes import synthetic_clip

    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    ts = NOW.isoformat(timespec="seconds")
    rid = NOW.strftime("%Y-%m-%d_%H-%M-%S")
    d = data / "clips" / "venus" / rid
    synthetic_clip(d / "video.mp4", frames=12)
    (d / "detections.json").write_text(json.dumps({"has_cat": False, "has_human": False, "analyzed_at": ts, "frames": []}))
    with ArchiveIndex(data / "archive.db") as index:
        index.upsert({"camera_id": "venus", "id": rid, "ts": epoch(ts), "timestamp": ts, "size": 1,
                      "analyzed": True, "has_cat": False, "has_human": False, "saved": False,
                      "archived_at": ts, "last_seen_at": ts})

    # The stub says cat; the node said no cat: one disagreement, nothing written.
    code = main(["analyze", "--compare"], now=NOW, ntfy=FakeNtfy().client(),
                detector_factory=lambda cfg: _StubDetector())

    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "venus" in out and "disagree     1" in out
    with ArchiveIndex(data / "archive.db") as index:
        row = index.get("venus", rid)
        assert row["has_cat"] is False and row["analyzed_by"] == "node"  # migrated, untouched by compare


def test_analyze_force_reanalyzes(data, tmp_path):
    from catcam.archive.index import ArchiveIndex, epoch
    from tests.archive_fakes import synthetic_clip

    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    ts = NOW.isoformat(timespec="seconds")
    rid = NOW.strftime("%Y-%m-%d_%H-%M-%S")
    d = data / "clips" / "venus" / rid
    synthetic_clip(d / "video.mp4", frames=12)
    with ArchiveIndex(data / "archive.db") as index:
        index.upsert({"camera_id": "venus", "id": rid, "ts": epoch(ts), "timestamp": ts, "size": 1,
                      "analyzed": True, "has_cat": False, "has_human": False, "saved": False,
                      "archived_at": ts, "last_seen_at": ts, "analyzed_by": "node"})

    assert main(["analyze"], now=NOW, ntfy=FakeNtfy().client(), detector_factory=lambda cfg: _StubDetector()) == EXIT_OK
    with ArchiveIndex(data / "archive.db") as index:
        assert index.get("venus", rid)["analyzed_by"] == "node"  # default: only unanalyzed

    assert main(["analyze", "--force"], now=NOW, ntfy=FakeNtfy().client(), detector_factory=lambda cfg: _StubDetector()) == EXIT_OK
    with ArchiveIndex(data / "archive.db") as index:
        row = index.get("venus", rid)
        assert row["analyzed_by"] == "jupiter" and row["has_cat"] is True


def test_a_detector_that_fails_to_load_does_not_stop_the_copy(data, caplog):
    venus = FakeNode()
    venus.add(NOW - timedelta(minutes=30), analyzed=False)
    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])

    def broken(cfg):
        raise RuntimeError("corrupt model")

    with caplog.at_level("ERROR"):
        code = main(["sync"], now=NOW, http_for=lambda c: venus.client(), ntfy=FakeNtfy().client(),
                    disk_free=lambda p: 10**12, detector_factory=broken)

    assert code == EXIT_OK
    assert "copying without detection" in caplog.text
    assert len(list((data / "clips" / "venus").iterdir())) == 1


def test_analyze_respects_the_lock(data):
    _write_config_with_topic(data, [{"id": "venus", "name": "Venus", "url": "http://fake"}])
    holder = data.joinpath("archive.lock").open("a+")
    fcntl.flock(holder, fcntl.LOCK_EX)
    built = []
    try:
        code = main(["analyze"], now=NOW, ntfy=FakeNtfy().client(), detector_factory=lambda cfg: built.append(1) or _StubDetector())
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()
    assert code == EXIT_OK
    assert not data.joinpath("archive.db").exists()
