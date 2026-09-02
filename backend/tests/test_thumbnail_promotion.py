import sys
import types
from pathlib import Path

import cv2
import numpy as np
import pytest

from catcam.monitoring.detection import Detection


@pytest.fixture(autouse=True)
def isolated_db():
    from catcam.recordings import repository as db
    db.close_db()
    yield
    db.close_db()


@pytest.fixture(autouse=True)
def fake_camera_module(monkeypatch):
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    sys.modules.pop("catcam.recordings.analyzer", None)
    sys.modules.pop("catcam.recordings.thumbnails", None)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    yield
    sys.modules.pop("catcam.recordings.analyzer", None)
    sys.modules.pop("catcam.recordings.thumbnails", None)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)


class FakeCapture:
    """Stands in for cv2.VideoCapture over a list of BGR numpy frames."""

    def __init__(self, frames, opened=True):
        self.frames = frames
        self.opened = opened
        self.pos = 0
        self.released = False

    def isOpened(self):
        return self.opened

    def get(self, prop):
        if prop == cv2.CAP_PROP_FRAME_COUNT:
            return len(self.frames)
        if prop == cv2.CAP_PROP_FPS:
            return 10.0
        return 0.0

    def set(self, prop, value):
        self.pos = int(value)

    def read(self):
        if self.pos >= len(self.frames):
            return False, None
        return True, self.frames[self.pos]

    def release(self):
        self.released = True


class StubDetector:
    """Returns canned detections per read order; frames are read index 0..9."""

    def __init__(self, results_by_index):
        self.results_by_index = results_by_index
        self.calls = 0

    def detect(self, frame_bytes):
        result = self.results_by_index.get(self.calls, [])
        self.calls += 1
        return result

    def annotate(self, frame_bytes, detections):
        return b"annotated"


def _flat_frame(value):
    return np.full((64, 64, 3), value, dtype=np.uint8)


def _detailed_frame(seed):
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)


def _setup(
    tmp_path,
    monkeypatch,
    frames,
    results_by_index,
    opened=True,
    trigger_bytes=b"trigger-frame",
):
    """Build an analyzer with a recording dir holding a trigger thumbnail."""
    from catcam.recordings import repository as db

    db.init_db(tmp_path / "recordings.db")

    rec_dir = tmp_path / "2026-06-01_12-00-00"
    rec_dir.mkdir(exist_ok=True)
    (rec_dir / "video.mp4").write_bytes(b"video")
    if trigger_bytes is not None:
        (rec_dir / "thumbnail.jpg").write_bytes(trigger_bytes)

    db.insert_recording("2026-06-01_12-00-00", "2026-06-01 12:00:00", 5, True)

    from catcam.recordings.analyzer import RecordingAnalyzer
    import catcam.recordings.analyzer as analyzer_module

    capture = FakeCapture(frames, opened=opened)
    monkeypatch.setattr(analyzer_module.cv2, "VideoCapture", lambda path: capture)
    monkeypatch.setattr(analyzer_module, "get_detector", lambda: StubDetector(results_by_index))
    return RecordingAnalyzer(), rec_dir, capture


def test_frame_with_a_subject_replaces_the_trigger_thumbnail(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})
    analyzer.analyze(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[3])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_clip_without_detections_promotes_the_sharpest_frame(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[7] = _detailed_frame(7)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})
    analyzer.analyze(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[7])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_unreadable_video_leaves_the_trigger_thumbnail_untouched(tmp_path, monkeypatch):
    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, [], {}, opened=False)
    analyzer.analyze(rec_dir)

    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-frame"


def test_frame_scoring_failure_still_persists_analysis(tmp_path, monkeypatch):
    """A raise while scoring a candidate must not cost the recording its analysis."""
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})

    import catcam.recordings.analyzer as analyzer_module

    def boom(_bgr):
        raise cv2.error("bad channel count")

    monkeypatch.setattr(analyzer_module, "sharpness", boom)

    analyzer.analyze(rec_dir)

    payload = db.get_recording_detections("2026-06-01_12-00-00")
    assert payload is not None
    assert payload["analyzed_at"]
    assert [f["frame_index"] for f in payload["frames"]] == [3]
    # Every candidate failed, so the trigger thumbnail is left alone.
    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-frame"
    assert (rec_dir / "frames" / "00003.jpg").exists()


def test_promotion_failure_still_persists_analysis(tmp_path, monkeypatch):
    """A raise while promoting the winner must not cost the recording its analysis."""
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})

    import catcam.recordings.analyzer as analyzer_module

    def boom(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(analyzer_module.db, "set_has_thumbnail", boom)

    analyzer.analyze(rec_dir)

    payload = db.get_recording_detections("2026-06-01_12-00-00")
    assert payload is not None
    assert payload["analyzed_at"]
    assert [f["frame_index"] for f in payload["frames"]] == [3]
    assert (rec_dir / "frames" / "00003.jpg").exists()


def test_sharper_trigger_thumbnail_survives_a_clip_with_no_subject(tmp_path, monkeypatch):
    """Promotion must never downgrade: the trigger frame competes like any sample."""
    frames = [_flat_frame(10 + i) for i in range(10)]
    trigger = bytes(cv2.imencode(".jpg", _detailed_frame(42))[1])

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {}, trigger_bytes=trigger)
    analyzer.analyze(rec_dir)

    assert (rec_dir / "thumbnail.jpg").read_bytes() == trigger


def test_sampled_subject_frame_beats_a_sharper_trigger_thumbnail(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    trigger = bytes(cv2.imencode(".jpg", _detailed_frame(42))[1])
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {5: [cat]}, trigger_bytes=trigger)
    analyzer.analyze(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[5])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_undecodable_trigger_thumbnail_still_allows_promotion(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[7] = _detailed_frame(7)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {}, trigger_bytes=b"not-a-jpeg")
    analyzer.analyze(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[7])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_missing_trigger_thumbnail_still_allows_promotion(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[7] = _detailed_frame(7)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {}, trigger_bytes=None)
    analyzer.analyze(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[7])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_thumbnail_is_written_via_a_temp_file_then_replaced(tmp_path, monkeypatch):
    """Readers must never observe a truncated thumbnail, so writes are atomic."""
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})

    import catcam.recordings.analyzer as analyzer_module

    seen: list[tuple[str, str, bytes]] = []
    real_replace = analyzer_module.os.replace

    def spy_replace(src, dst):
        seen.append((str(src), str(dst), Path(src).read_bytes()))
        real_replace(src, dst)

    monkeypatch.setattr(analyzer_module.os, "replace", spy_replace)

    analyzer.analyze(rec_dir)

    from catcam.recordings.thumbnails import SMALL_THUMBNAIL_NAME

    expected = bytes(cv2.imencode(".jpg", frames[3])[1])
    # Promotion writes two files — the full-resolution thumbnail and the small
    # copy the list is served — and both have to be atomic for the same reason.
    by_dst = {Path(dst).name: (src, payload) for src, dst, payload in seen}
    assert set(by_dst) == {"thumbnail.jpg", SMALL_THUMBNAIL_NAME}
    for name, (src, payload) in by_dst.items():
        assert Path(src).parent == rec_dir, f"{name} staged outside the recording dir"
        assert payload, f"{name} was replaced in from an empty file"
    assert by_dst["thumbnail.jpg"][1] == expected
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected
    assert list(rec_dir.glob("thumbnail.jpg.*")) == []
    assert list(rec_dir.glob(f"{SMALL_THUMBNAIL_NAME}.*")) == []


def test_failed_replace_leaves_the_previous_thumbnail_intact(tmp_path, monkeypatch):
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})

    import catcam.recordings.analyzer as analyzer_module

    def boom(_src, _dst):
        raise OSError("No space left on device")

    monkeypatch.setattr(analyzer_module.os, "replace", boom)

    analyzer.analyze(rec_dir)

    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-frame"
    assert list(rec_dir.glob("thumbnail.jpg.*")) == []
    payload = db.get_recording_detections("2026-06-01_12-00-00")
    assert payload is not None
    assert payload["analyzed_at"]


def test_deleted_recording_directory_is_not_resurrected(tmp_path, monkeypatch):
    """A purge racing analysis must not leave a lone thumbnail behind."""
    import shutil

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})

    import catcam.recordings.analyzer as analyzer_module

    real_pick = analyzer_module.pick_best

    def pick_then_purge(candidates):
        best = real_pick(candidates)
        shutil.rmtree(rec_dir, ignore_errors=True)
        return best

    monkeypatch.setattr(analyzer_module, "pick_best", pick_then_purge)

    analyzer.analyze(rec_dir)

    assert not rec_dir.exists()


def test_promotion_marks_the_recording_as_having_a_thumbnail(tmp_path, monkeypatch):
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[2] = _detailed_frame(2)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})
    db.set_has_thumbnail("2026-06-01_12-00-00", False)

    analyzer.analyze(rec_dir)

    recs = db.list_recordings()
    assert recs[0]["has_thumbnail"] is True


def test_clip_shorter_than_the_sample_count_still_persists_analysis(tmp_path, monkeypatch):
    """A 5-frame clip must not sample the same index twice.

    detection_frames is keyed on (recording_id, frame_index), so duplicate
    indices used to fail the whole insert and leave the clip unanalyzed.
    """
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(5)]
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    every_frame = {i: [cat] for i in range(10)}

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, every_frame)
    analyzer.analyze(rec_dir)

    result = db.get_recording_detections("2026-06-01_12-00-00")
    assert result is not None
    assert result["has_cat"] is True
    assert [f["frame_index"] for f in result["frames"]] == [0, 1, 2, 3, 4]


def test_promotion_refreshes_the_small_thumbnail(tmp_path, monkeypatch):
    """The list is served thumbnail_sm.jpg, so a promotion that does not refresh
    it would show the trigger frame forever."""
    from catcam.recordings.thumbnails import SMALL_THUMBNAIL_NAME

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})
    (rec_dir / SMALL_THUMBNAIL_NAME).write_bytes(b"stale-trigger-copy")

    analyzer.analyze(rec_dir)

    small = cv2.imread(str(rec_dir / SMALL_THUMBNAIL_NAME), cv2.IMREAD_COLOR)
    assert small is not None
    # Frames are 64px wide, under the downscale threshold, so the promoted frame
    # comes through at its own size rather than being upscaled.
    assert small.shape[:2] == (64, 64)


def test_failed_small_write_drops_the_stale_copy(tmp_path, monkeypatch):
    """If the promoted frame cannot be downscaled, the old small copy must go:
    serving it would pin the list to the trigger frame that was just replaced.
    Falling back to the full-size promoted thumbnail is the lesser cost."""
    from catcam.recordings.thumbnails import SMALL_THUMBNAIL_NAME
    import catcam.recordings.analyzer as analyzer_module

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})
    (rec_dir / SMALL_THUMBNAIL_NAME).write_bytes(b"stale-trigger-copy")

    monkeypatch.setattr(
        analyzer_module, "write_small_thumbnail", lambda jpeg, path: False
    )

    analyzer.analyze(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[3])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected
    assert not (rec_dir / SMALL_THUMBNAIL_NAME).exists()


def test_small_thumbnail_failure_still_persists_analysis(tmp_path, monkeypatch):
    """A raise while writing the small copy must not cost the recording its
    detections — the thumbnail is a nice-to-have bolted onto analysis."""
    from catcam.recordings import repository as db
    import catcam.recordings.analyzer as analyzer_module

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    analyzer, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})

    def boom(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(analyzer_module, "write_small_thumbnail", boom)

    analyzer.analyze(rec_dir)

    payload = db.get_recording_detections("2026-06-01_12-00-00")
    assert payload is not None
    assert payload["analyzed_at"]
    assert [f["frame_index"] for f in payload["frames"]] == [3]
