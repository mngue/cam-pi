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


VENUS = {"id": "venus", "name": "Venus", "url": "http://fake"}


def held_clip(data, rid, *, video: bytes | None = None, analyzed=False, saved=False, ts=None):
    """A clip as ingest leaves it: on disk and indexed."""
    from catcam.archive.index import ArchiveIndex
    from catcam.archive.layout import index_row

    d = data / "clips" / "venus" / rid
    d.mkdir(parents=True)
    if video is not None:
        (d / "video.mp4").write_bytes(video)
    (d / "meta.json").write_text("{}")
    when = ts or datetime.strptime(rid, "%Y-%m-%d_%H-%M-%S").replace(tzinfo=TZ).isoformat()
    with ArchiveIndex(data / "archive.db") as index:
        assert index.insert_unless_pruned(index_row(
            "venus", {"id": rid, "timestamp": when, "analyzed": analyzed, "saved": saved},
            size=len(video or b""), archived_at=when, seen_at=when,
        ))
    return d


def test_maintain_two_nodes_one_offline_exits_zero_and_checks_the_other(data, caplog):
    venus, office = FakeNode(), FakeNode()
    office.offline = True
    write_config(data, [VENUS, {"id": "officepi", "name": "Office", "url": "http://fake"}])

    with caplog.at_level("INFO"):
        code = run(["maintain"], {"venus": venus, "officepi": office})

    assert code == EXIT_OK
    assert "officepi: error" in caplog.text and "camera unreachable" in caplog.text
    assert "venus: ok. reconciled 0, removed 0, 0 waiting to upload" in caplog.text
    assert venus.requests == ["/status"]
    assert data.joinpath("archive.db").exists()


def test_maintain_runs_retention(data):
    from catcam.archive.index import ArchiveIndex

    old = (NOW - timedelta(days=40)).strftime("%Y-%m-%d_%H-%M-%S")
    held_clip(data, old, video=b"v")
    write_config(data, [VENUS], archive={"max_age_days": 14})

    assert run(["maintain"], {"venus": FakeNode()}) == EXIT_OK
    with ArchiveIndex(data / "archive.db") as index:
        assert index.get("venus", old) is None
        assert index.is_pruned("venus", old)
    assert not (data / "clips" / "venus" / old).exists()


def test_missing_archive_block_exits_2_and_alerts_once_a_day(data):
    data.joinpath("config.json").write_text(json.dumps({"cameras": [], "settings": {}}))
    ntfy = FakeNtfy()

    assert run(["maintain"], {}, ntfy=ntfy) == EXIT_CONFIG
    assert run(["maintain"], {}, ntfy=ntfy, now=NOW + timedelta(minutes=10)) == EXIT_CONFIG
    assert run(["maintain"], {}, ntfy=ntfy, now=NOW + timedelta(hours=23)) == EXIT_CONFIG
    assert len(ntfy.posts) == 1
    assert ntfy.posts[0][0] == "/env-topic"
    assert 'no "archive" block' in ntfy.posts[0][2]

    assert run(["maintain"], {}, ntfy=ntfy, now=NOW + timedelta(hours=25)) == EXIT_CONFIG
    assert len(ntfy.posts) == 2
    assert not data.joinpath("archive.db").exists()


def test_a_held_lock_makes_maintain_exit_without_touching_anything(data, caplog):
    venus = FakeNode()
    write_config(data, [VENUS])
    holder = data.joinpath("archive.lock").open("a+")
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        with caplog.at_level("INFO"):
            code = run(["maintain"], {"venus": venus})
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()

    assert code == EXIT_OK
    assert "another run holds" in caplog.text
    assert venus.requests == []


def test_camera_alert_fires_once_after_the_threshold(data):
    office = FakeNode()
    office.offline = True
    write_config(data, [{"id": "officepi", "name": "Office", "url": "http://fake"}],
                 settings={"ntfy_topic": "settings-topic"})
    ntfy = FakeNtfy()

    for minutes in (0, 30, 60):
        run(["maintain"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(minutes=minutes))
    assert ntfy.posts == []

    run(["maintain"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(hours=6, minutes=1))
    assert len(ntfy.posts) == 1
    assert ntfy.posts[0][0] == "/settings-topic"
    assert "officepi isn't archiving since" in ntfy.posts[0][2]

    run(["maintain"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(hours=12))
    assert len(ntfy.posts) == 1


def test_a_camera_that_stopped_pushing_alerts_after_the_threshold(data):
    venus = FakeNode()
    venus.upload = {"enabled": True, "pending": 12, "last_success_at": (NOW - timedelta(hours=2)).isoformat()}
    write_config(data, [VENUS], settings={"ntfy_topic": "t"})
    ntfy = FakeNtfy()

    run(["maintain"], {"venus": venus}, ntfy=ntfy)
    assert ntfy.posts == []
    run(["maintain"], {"venus": venus}, ntfy=ntfy, now=NOW + timedelta(hours=6, minutes=1))
    assert len(ntfy.posts) == 1
    assert "12 clip(s) waiting to upload" in ntfy.posts[0][2]


def test_camera_filter_and_unknown_camera(data):
    venus, pi4 = FakeNode(), FakeNode()
    write_config(data, [VENUS, {"id": "pi4cam", "name": "Pi4", "url": "http://fake"}])

    assert run(["maintain", "--camera", "pi4cam"], {"venus": venus, "pi4cam": pi4}) == EXIT_OK
    assert pi4.requests == ["/status"] and venus.requests == []
    assert run(["maintain", "--camera", "nope"], {"venus": venus, "pi4cam": pi4}) == 1


def test_stats_prints_a_table(data, capsys):
    held_clip(data, (NOW - timedelta(hours=1)).strftime("%Y-%m-%d_%H-%M-%S"), video=b"v", saved=True)
    write_config(data, [VENUS])
    run(["maintain"], {"venus": FakeNode()})

    assert run(["stats"], {}) == EXIT_OK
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


def test_sync_is_gone(data):
    write_config(data, [VENUS])
    with pytest.raises(SystemExit):
        run(["sync"], {"venus": FakeNode()})


# -- regressions from the review ------------------------------------------


def test_removed_camera_stops_alerting(data):
    office = FakeNode()
    office.offline = True
    write_config(data, [{"id": "officepi", "name": "Office", "url": "http://fake"}])
    ntfy = FakeNtfy()
    run(["maintain"], {"officepi": office}, ntfy=ntfy)
    run(["maintain"], {"officepi": office}, ntfy=ntfy, now=NOW + timedelta(hours=7))
    assert len(ntfy.posts) == 1

    write_config(data, [])
    run(["maintain"], {}, ntfy=ntfy, now=NOW + timedelta(hours=40))
    assert len(ntfy.posts) == 1


def test_junk_alert_state_does_not_break_the_config_error_path(data):
    data.joinpath("config.json").write_text("{not json")
    data.joinpath("alert-state.json").write_text(json.dumps({"config": 5}))

    ntfy = FakeNtfy()
    assert run(["maintain"], {}, ntfy=ntfy) == EXIT_CONFIG
    assert len(ntfy.posts) == 1


# -- analyze -----------------------------------------------------------------


def _write_config_with_topic(data, cameras, topic="t", archive=None):
    write_config(data, cameras, archive=archive or {}, settings={"ntfy_topic": topic})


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


def _analyze(data, *, now=NOW, ntfy=None, factory=None, argv=("analyze",)):
    return main(list(argv), now=now, ntfy=(ntfy or FakeNtfy()).client(),
                detector_factory=factory or (lambda cfg: _StubDetector()))


def test_analyze_pending_and_notify_once_per_cooldown(data, tmp_path):
    from catcam.archive.index import ArchiveIndex
    from tests.archive_fakes import synthetic_clip

    # Two cats 2 minutes apart: one notification.
    for mins in (10, 12):
        rid = (NOW - timedelta(minutes=mins)).strftime("%Y-%m-%d_%H-%M-%S")
        held_clip(data, rid, video=synthetic_clip(tmp_path / f"{rid}.mp4", frames=12).read_bytes())
    _write_config_with_topic(data, [VENUS])
    ntfy = FakeNtfy()

    assert _analyze(data, ntfy=ntfy) == EXIT_OK

    with ArchiveIndex(data / "archive.db") as index:
        assert index.pending_count() == 0
        assert all(r["has_cat"] for r in index.page(camera_id="venus")[0])
    cat_posts = [p for p in ntfy.posts if p[1] and p[1].startswith("Cat on")]
    assert len(cat_posts) == 1
    assert "Venus" in cat_posts[0][2]


def test_an_old_cat_is_analyzed_but_not_announced(data, tmp_path):
    from catcam.archive.index import ArchiveIndex
    from tests.archive_fakes import synthetic_clip

    rid = (NOW - timedelta(hours=2)).strftime("%Y-%m-%d_%H-%M-%S")
    held_clip(data, rid, video=synthetic_clip(tmp_path / "c.mp4", frames=12).read_bytes())
    _write_config_with_topic(data, [VENUS])
    ntfy = FakeNtfy()

    assert _analyze(data, ntfy=ntfy) == EXIT_OK

    with ArchiveIndex(data / "archive.db") as index:
        assert index.get("venus", rid)["has_cat"] is True
    assert ntfy.posts == []


def test_analyze_with_nothing_pending_never_builds_the_detector(data, caplog):
    _write_config_with_topic(data, [VENUS])
    built = []

    with caplog.at_level("INFO"):
        code = _analyze(data, factory=lambda cfg: built.append(1))

    assert code == EXIT_OK
    assert built == []
    assert "nothing to analyze" in caplog.text


def test_analyze_without_a_model_exits_zero_and_leaves_clips_pending(data):
    from catcam.archive.index import ArchiveIndex

    held_clip(data, (NOW - timedelta(minutes=5)).strftime("%Y-%m-%d_%H-%M-%S"), video=b"v")
    _write_config_with_topic(data, [VENUS])

    assert _analyze(data, factory=lambda cfg: None) == EXIT_OK
    with ArchiveIndex(data / "archive.db") as index:
        assert index.pending_count() == 1


def test_analyze_takes_a_bounded_batch(data, tmp_path):
    from catcam.archive.index import ArchiveIndex
    from tests.archive_fakes import synthetic_clip

    video = synthetic_clip(tmp_path / "c.mp4", frames=12).read_bytes()
    for mins in range(5):
        held_clip(data, (NOW - timedelta(hours=3, minutes=mins)).strftime("%Y-%m-%d_%H-%M-%S"), video=video)
    _write_config_with_topic(data, [VENUS], archive={"analysis_batch": 2})

    assert _analyze(data) == EXIT_OK
    with ArchiveIndex(data / "archive.db") as index:
        assert index.pending_count() == 3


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
