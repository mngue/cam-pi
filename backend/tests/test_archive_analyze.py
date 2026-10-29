import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from catcam.archive import analyze
from catcam.archive.config import ArchiveConfig, GIB
from catcam.archive.index import ArchiveIndex, epoch
from tests.archive_fakes import FakeDetector, detection, fake_bytes, synthetic_clip

TZ = timezone(timedelta(hours=-4))
NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=TZ)


@pytest.fixture
def env(tmp_path):
    config = ArchiveConfig(
        data_dir=tmp_path, clips_dir=tmp_path / "clips", max_age_days=14, max_bytes=100 * GIB,
        min_free_bytes=0, analysis_grace_seconds=0, page_size=200, alert_after_hours=6, ntfy_topic="",
    )
    with ArchiveIndex(config.db_path) as index:
        yield config, index


def stored_clip(config, index, camera_id="venus", when=NOW, *, frames=30, with_video=True, analyzed=False):
    rid = when.strftime("%Y-%m-%d_%H-%M-%S")
    ts = when.isoformat(timespec="seconds")
    d = config.clips_dir / camera_id / rid
    d.mkdir(parents=True)
    if with_video:
        synthetic_clip(d / "video.mp4", frames=frames)
    else:
        (d / "video.mp4").write_bytes(b"not a video")
    # The trigger thumbnail is a flat image: low sharpness, so any textured
    # sample beats it on a tie of zero subject score.
    import cv2
    import numpy as np

    flat = np.full((240, 320, 3), 90, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", flat)
    (d / "thumbnail_sm.jpg").write_bytes(bytes(buf))
    (d / "meta.json").write_text(json.dumps({"id": rid, "camera_id": camera_id}))
    index.upsert({
        "camera_id": camera_id, "id": rid, "ts": epoch(ts), "timestamp": ts, "size": 1,
        "analyzed": analyzed, "has_cat": False, "has_human": False, "saved": False,
        "archived_at": ts, "last_seen_at": ts,
    })
    return d, rid


def test_hits_produce_frames_rows_flags_and_a_promoted_thumbnail(env):
    config, index = env
    d, rid = stored_clip(config, index)
    trigger = (d / "thumbnail_sm.jpg").read_bytes()
    # Samples are the 10 evenly spaced indices of 30 frames: 0,3,...,27.
    # Hit on the 2nd and 4th sampled frames (indices 3 and 9).
    det = FakeDetector({1: [detection("cat", 0.9, w=0.4, h=0.4)], 3: [detection("person", 0.7)]})

    result = analyze.analyze_clip(d, "venus", rid, index=index, detector=det, now=NOW)

    assert result.error is None
    assert result.has_cat and result.has_human
    assert result.frames_with_hits == 2
    assert det.calls == 10
    assert sorted(p.name for p in (d / "frames").iterdir()) == ["00003.jpg", "00009.jpg"]
    assert (d / "frames" / "00003.jpg").read_bytes().endswith(b"<annotated>")

    row = index.get("venus", rid)
    assert row["analyzed"] and row["has_cat"] and row["has_human"] and row["analyzed_by"] == "jupiter"
    assert row["analyzed_at"] == NOW.isoformat(timespec="seconds")
    payload = index.get_detections("venus", rid)
    assert [f["frame_index"] for f in payload["frames"]] == [3, 9]
    assert payload["frames"][0]["detections"][0]["class"] == "cat"
    assert payload["frames"][0]["timestamp_sec"] == 0.3

    # The cat frame (highest subject score) was promoted, through .part.
    assert result.thumbnail_promoted
    assert (d / "thumbnail_sm.jpg").read_bytes() != trigger
    assert not any(p.suffix == ".part" for p in d.rglob("*"))

    on_disk = json.loads((d / "detections.json").read_text())
    assert on_disk["has_cat"] and on_disk["analyzed_by"] == "jupiter"
    meta = json.loads((d / "meta.json").read_text())
    assert meta["analyzed"] is True and meta["has_cat"] is True and meta["id"] == rid
    assert row["size"] > 1  # refreshed to the directory's real size


def test_no_hits_keeps_the_trigger_thumbnail_when_it_is_sharper(env):
    config, index = env
    d, rid = stored_clip(config, index)
    # With no subject anywhere the ranking falls through to sharpness, so
    # give the trigger far more texture than the flat synthetic frames: a
    # checkerboard has a huge Laplacian variance.
    import cv2
    import numpy as np

    board = (np.indices((240, 320)).sum(axis=0) % 2 * 255).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(board, cv2.COLOR_GRAY2BGR))
    (d / "thumbnail_sm.jpg").write_bytes(bytes(buf))
    trigger = (d / "thumbnail_sm.jpg").read_bytes()

    result = analyze.analyze_clip(d, "venus", rid, index=index, detector=FakeDetector(), now=NOW)

    assert result.error is None and not result.has_cat and not result.has_human
    assert not (d / "frames").exists()
    assert (d / "thumbnail_sm.jpg").read_bytes() == trigger
    assert not result.thumbnail_promoted
    row = index.get("venus", rid)
    assert row["analyzed"] and row["analyzed_by"] == "jupiter"
    assert index.get_detections("venus", rid)["frames"] == []


def test_undecodable_video_is_marked_analyzed_with_an_error_and_never_raises(env, caplog):
    config, index = env
    d, rid = stored_clip(config, index, with_video=False)

    result = analyze.analyze_clip(d, "venus", rid, index=index, detector=FakeDetector(), now=NOW)

    assert result.error == "no decodable frames"
    row = index.get("venus", rid)
    assert row["analyzed"] and row["analyzed_by"] == "jupiter" and not row["has_cat"]
    assert index.unanalyzed() == []


def test_short_clip_dedupes_sample_indices(env):
    config, index = env
    d, rid = stored_clip(config, index, frames=4)
    det = FakeDetector({i: [detection("cat")] for i in range(10)})

    result = analyze.analyze_clip(d, "venus", rid, index=index, detector=det, now=NOW)

    assert result.error is None
    assert det.calls == 4  # indices 0,1,2,3 once each
    assert [f["frame_index"] for f in index.get_detections("venus", rid)["frames"]] == [0, 1, 2, 3]


def test_migrate_json_fills_tables_once(env):
    config, index = env
    d, rid = stored_clip(config, index, analyzed=True)
    (d / "detections.json").write_text(json.dumps({
        "has_cat": True, "has_human": False, "analyzed_at": "2026-10-20T10:00:00-04:00",
        "frames": [{"frame_index": 5, "timestamp_sec": 0.5, "thumbnail": "00005.jpg",
                    "detections": [{"class": "cat", "confidence": 0.8, "box": {"x": 0, "y": 0, "w": 0.5, "h": 0.5}}]}],
    }))
    d2, rid2 = stored_clip(config, index, when=NOW - timedelta(minutes=1), analyzed=True)  # no detections.json
    d3, rid3 = stored_clip(config, index, when=NOW - timedelta(minutes=2), analyzed=True)
    (d3 / "detections.json").write_text("{broken")

    # rid (file) and rid2 (no file: settled as node-analyzed, no frames) are
    # migrated; rid3 (unreadable file) is skipped and logged.
    assert analyze.migrate_json(config.clips_dir, index) == 2
    assert analyze.migrate_json(config.clips_dir, index) == 0

    row = index.get("venus", rid)
    assert row["analyzed_by"] == "node" and row["has_cat"] is True
    assert index.get_detections("venus", rid)["frames"][0]["frame_index"] == 5
    assert index.get("venus", rid2)["analyzed_by"] == "node"
    assert index.get_detections("venus", rid2)["frames"] == []
    assert index.get("venus", rid3)["analyzed_by"] is None


def test_config_detection_fields(monkeypatch, tmp_path):
    from catcam.archive.config import load_archive_config

    monkeypatch.setenv("CATCAM_DATA_DIR", str(tmp_path))
    (tmp_path / "config.json").write_text(json.dumps({
        "cameras": [], "archive": {"detection_confidence": 0.7, "detection_threads": 3, "model_path": "/m/x.onnx"},
        "settings": {"notification_cooldown": 120},
    }))
    config, _ = load_archive_config()
    assert config.detection_confidence == 0.7 and config.detection_threads == 3
    assert config.model_path == Path("/m/x.onnx") and config.notification_cooldown == 120
    assert config.analysis_batch == 50

    (tmp_path / "config.json").write_text(json.dumps({"archive": {"detection_confidence": 1.5}}))
    with pytest.raises(Exception, match="detection_confidence"):
        load_archive_config()


@pytest.mark.skipif(not (Path(__file__).parent.parent / "models" / "yolo11n.onnx").exists(), reason="model not downloaded")
def test_real_detector_runs_on_a_synthetic_clip(env):
    """Wiring only: the real ONNX detector loads with the thread cap and
    processes a drawn clip end to end. No assertion on what it finds in a
    moving rectangle."""
    config, index = env
    d, rid = stored_clip(config, index)

    detector = analyze.build_detector(config)
    assert detector.backend == "cpu"
    result = analyze.analyze_clip(d, "venus", rid, index=index, detector=detector, now=NOW)

    assert result.error is None
    assert index.get("venus", rid)["analyzed"]


# -- regressions from the phase 3 review --------------------------------------


def test_sample_sharpness_is_scored_at_the_thumbnail_scale(env):
    """A full-res frame has ~2.5x the Laplacian variance of its 320px
    copy; scored raw, a sample would beat the trigger on every empty clip."""
    import cv2
    import numpy as np

    config, index = env
    d, rid = stored_clip(config, index, frames=12)
    # Re-encode a large, textured clip and a trigger made from one of its
    # own frames through write_small_thumbnail: same content, same scale.
    rng = np.random.default_rng(1)
    big = (rng.integers(0, 255, (720, 1280, 3))).astype(np.uint8)
    synthetic_clip(d / "video.mp4", frames=12, size=(1280, 720))
    writer = cv2.VideoWriter(str(d / "video.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (1280, 720))
    for _ in range(12):
        writer.write(big)
    writer.release()
    from catcam.recordings.thumbnails import write_small_thumbnail

    ok, buf = cv2.imencode(".jpg", big)
    write_small_thumbnail(bytes(buf), d / "thumbnail_sm.jpg")
    trigger = (d / "thumbnail_sm.jpg").read_bytes()

    result = analyze.analyze_clip(d, "venus", rid, index=index, detector=FakeDetector(), now=NOW)

    # Same noise field on both sides, scored at the same scale: no sample
    # can be decisively sharper than the trigger, so the trigger stays.
    assert result.error is None and not result.thumbnail_promoted
    assert (d / "thumbnail_sm.jpg").read_bytes() == trigger


def test_detector_exception_leaves_the_clip_unanalyzed_for_retry(env):
    config, index = env
    d, rid = stored_clip(config, index)

    class Flaky:
        backend = "flaky"

        def detect(self, frame):
            raise RuntimeError("ort transient")

        def annotate(self, f, d):
            return f

    with pytest.raises(RuntimeError):
        analyze.analyze_clip(d, "venus", rid, index=index, detector=Flaky(), now=NOW)

    assert index.get("venus", rid)["analyzed"] is False


def test_migrate_json_honours_jupiter_provenance_and_settles_missing_files(env):
    config, index = env
    d, rid = stored_clip(config, index, analyzed=True)
    (d / "detections.json").write_text(json.dumps({"has_cat": True, "has_human": False, "analyzed_at": "j",
                                                    "analyzed_by": "jupiter", "frames": []}))
    d2, rid2 = stored_clip(config, index, when=NOW - timedelta(minutes=1), analyzed=True)  # no file at all
    index.conn.execute("UPDATE recordings SET has_cat = 1 WHERE id = ?", (rid2,))

    assert analyze.migrate_json(config.clips_dir, index) == 2
    assert index.get("venus", rid)["analyzed_by"] == "jupiter"
    row2 = index.get("venus", rid2)
    assert row2["analyzed_by"] == "node" and row2["has_cat"] is True
    assert analyze.migrate_json(config.clips_dir, index) == 0  # nothing re-scanned
