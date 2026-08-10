import sys
import types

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
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    yield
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


def _setup(tmp_path, monkeypatch, frames, results_by_index, opened=True):
    """Build a state machine with a recording dir holding a trigger thumbnail."""
    from catcam.state import CameraStateMachine

    sm = CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")

    rec_dir = tmp_path / "2026-06-01_12-00-00"
    rec_dir.mkdir(exist_ok=True)
    (rec_dir / "video.mp4").write_bytes(b"video")
    (rec_dir / "thumbnail.jpg").write_bytes(b"trigger-frame")

    from catcam.recordings import repository as db
    db.insert_recording("2026-06-01_12-00-00", "2026-06-01 12:00:00", 5, True)

    import catcam.state.machine as machine

    capture = FakeCapture(frames, opened=opened)
    monkeypatch.setattr(machine.cv2, "VideoCapture", lambda path: capture)
    monkeypatch.setattr(machine, "get_detector", lambda: StubDetector(results_by_index))
    return sm, rec_dir, capture


def test_frame_with_a_subject_replaces_the_trigger_thumbnail(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})
    sm._analyze_recording(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[3])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_clip_without_detections_promotes_the_sharpest_frame(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[7] = _detailed_frame(7)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})
    sm._analyze_recording(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[7])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_unreadable_video_leaves_the_trigger_thumbnail_untouched(tmp_path, monkeypatch):
    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, [], {}, opened=False)
    sm._analyze_recording(rec_dir)

    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-frame"


def test_frame_scoring_failure_still_persists_analysis(tmp_path, monkeypatch):
    """A raise while scoring a candidate must not cost the recording its analysis."""
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})

    import catcam.state.machine as machine

    def boom(_bgr):
        raise cv2.error("bad channel count")

    monkeypatch.setattr(machine, "sharpness", boom)

    sm._analyze_recording(rec_dir)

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

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})

    import catcam.state.machine as machine

    def boom(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(machine.db, "set_has_thumbnail", boom)

    sm._analyze_recording(rec_dir)

    payload = db.get_recording_detections("2026-06-01_12-00-00")
    assert payload is not None
    assert payload["analyzed_at"]
    assert [f["frame_index"] for f in payload["frames"]] == [3]
    assert (rec_dir / "frames" / "00003.jpg").exists()


def test_promotion_marks_the_recording_as_having_a_thumbnail(tmp_path, monkeypatch):
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[2] = _detailed_frame(2)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})
    db.set_has_thumbnail("2026-06-01_12-00-00", False)

    sm._analyze_recording(rec_dir)

    recs = db.list_recordings()
    assert recs[0]["has_thumbnail"] is True
