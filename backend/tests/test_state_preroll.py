import importlib
import sys
import threading
import types
from datetime import datetime
from pathlib import Path

import pytest


class FakeMotionDetector:
    def detect(self, frame_a, frame_b, threshold, min_area, ignore_zones=None):
        return False


class FakeProcess:
    def cpu_percent(self, interval=None):
        return 0.0

    def memory_info(self):
        return types.SimpleNamespace(rss=0)


class FakeCamera:
    def __init__(self):
        self.started_pipelines = []
        self.stopped_pipelines = []
        self.frames = [b"a", b"b"]
        self.recordings = []
        self.start_calls = 0
        self.record_video_calls = []
        self.stop_calls = 0

    def start_monitoring_pipeline(self, pre_roll_seconds):
        self.started_pipelines.append(pre_roll_seconds)

    def stop_monitoring_pipeline(self, stop_camera=True):
        self.stopped_pipelines.append(stop_camera)

    def capture_detection_frame(self):
        return self.frames.pop(0) if self.frames else b"b"

    def record_with_preroll(self, filepath, duration, pre_roll_seconds):
        self.recordings.append((Path(filepath).name, duration, pre_roll_seconds))
        Path(filepath).write_bytes(b"video")

    def start(self):
        self.start_calls += 1

    def record_video(self, filepath, duration):
        self.record_video_calls.append((Path(filepath).name, duration))

    def stop(self):
        self.stop_calls += 1


class FailingMonitoringPipelineCamera(FakeCamera):
    def start_monitoring_pipeline(self, pre_roll_seconds):
        self.started_pipelines.append(pre_roll_seconds)
        raise RuntimeError("pre-roll encoder failed")


class FailingRecordingCamera(FakeCamera):
    def record_with_preroll(self, filepath, duration, pre_roll_seconds):
        self.recordings.append((Path(filepath).name, duration, pre_roll_seconds))
        raise RuntimeError("recording failed")


class FakeSettings:
    motion_detection_enabled = True
    motion_threshold = 25.0
    motion_min_area = 0.5
    motion_ignore_zones: list = []
    recording_duration = 30
    pre_record_seconds = 5
    notifications_enabled = False
    ntfy_topic = ""
    notification_cooldown = 300
    retention_days = 30
    inference_enabled = True


@pytest.fixture
def state_module(monkeypatch):
    fake_motion = types.ModuleType("motion")
    fake_motion.MotionDetector = FakeMotionDetector

    fake_detection = types.ModuleType("detection")
    fake_detection.get_detector = lambda: None

    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: FakeCamera()

    fake_cv2 = types.ModuleType("cv2")
    fake_cv2.CAP_PROP_FRAME_COUNT = 7
    fake_cv2.CAP_PROP_FPS = 5
    fake_cv2.CAP_PROP_POS_FRAMES = 1
    fake_cv2.VideoCapture = lambda path: None

    fake_psutil = types.ModuleType("psutil")
    fake_psutil.Process = lambda: FakeProcess()
    fake_psutil.virtual_memory = lambda: types.SimpleNamespace(percent=0)
    fake_psutil.sensors_temperatures = lambda: {}

    monkeypatch.setitem(sys.modules, "motion", fake_motion)
    monkeypatch.setitem(sys.modules, "detection", fake_detection)
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)

    # Importing the state machine pulls in the analyzer, which pulls in
    # thumbnails; both bind cv2 at import time. Drop them here and again on
    # teardown, or the fake cv2 outlives this fixture inside those modules.
    sys.modules.pop("catcam.recordings.analyzer", None)
    sys.modules.pop("catcam.recordings.thumbnails", None)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    module = importlib.import_module("catcam.state.machine")
    yield module
    sys.modules.pop("catcam.recordings.analyzer", None)
    sys.modules.pop("catcam.recordings.thumbnails", None)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)


class FixedDateTime(datetime):
    @classmethod
    def now(cls):
        return cls(2026, 6, 9, 12, 34, 56)


def test_check_motion_uses_running_pipeline_and_returns_trigger_thumbnail(tmp_path, state_module):
    camera = FakeCamera()
    settings = FakeSettings()
    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    sm._motion_detector.detect = lambda frame_a, frame_b, threshold, min_area, ignore_zones=None: True

    previous, detected, thumbnail = sm._check_motion(camera, settings, previous_frame=None)
    previous, detected, thumbnail = sm._check_motion(camera, settings, previous_frame=previous)

    assert camera.started_pipelines == [5, 5]
    assert camera.stop_calls == 0
    assert detected is True
    assert previous == b"b"
    assert thumbnail == b"b"


def test_check_motion_falls_back_to_camera_frame_when_preroll_start_fails(
    tmp_path,
    state_module,
):
    camera = FailingMonitoringPipelineCamera()
    settings = FakeSettings()
    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )

    previous, detected, thumbnail = sm._check_motion(camera, settings, previous_frame=None)

    assert camera.started_pipelines == [5]
    assert previous == b"a"
    assert detected is False
    assert thumbnail is None
    assert camera.stop_calls == 0


def test_record_uses_preroll_api_without_direct_camera_lifecycle(tmp_path, monkeypatch, state_module):
    camera = FakeCamera()
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(state_module, "datetime", FixedDateTime)
    monkeypatch.setattr(state_module.CameraStateMachine, "_notify", lambda self, message: None)
    monkeypatch.setattr(state_module.CameraStateMachine, "_free_disk_space", lambda self: None)
    from catcam.recordings.analyzer import RecordingAnalyzer
    monkeypatch.setattr(RecordingAnalyzer, "analyze", lambda self, rec_dir: None)

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    sm._record(thumbnail_frame=b"thumb")

    rec_dir = tmp_path / "2026-06-09_12-34-56"
    assert camera.recordings == [("video.mp4", 30, 5)]
    assert camera.start_calls == 0
    assert camera.record_video_calls == []
    assert camera.stop_calls == 0
    assert (rec_dir / "video.mp4").read_bytes() == b"video"
    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"thumb"


class InferenceDisabledSettings(FakeSettings):
    inference_enabled = False


class InlineThread:
    """Runs its target on start() so a test can assert on what was dispatched."""

    def __init__(self, target, args=(), daemon=None):
        self._target = target
        self._args = args

    def start(self):
        self._target(*self._args)


@pytest.mark.parametrize(
    ("settings_cls", "expect_analysis"),
    [(FakeSettings, True), (InferenceDisabledSettings, False)],
)
def test_record_dispatches_analysis_only_when_inference_is_enabled(
    tmp_path,
    monkeypatch,
    state_module,
    settings_cls,
    expect_analysis,
):
    camera = FakeCamera()
    analyzed = []
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: settings_cls())
    monkeypatch.setattr(state_module, "datetime", FixedDateTime)
    monkeypatch.setattr(state_module.CameraStateMachine, "_notify", lambda self, message: None)
    monkeypatch.setattr(state_module.CameraStateMachine, "_free_disk_space", lambda self: None)
    from catcam.recordings.analyzer import RecordingAnalyzer
    monkeypatch.setattr(RecordingAnalyzer, "analyze", lambda self, rec_dir: analyzed.append(rec_dir))

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    monkeypatch.setattr(state_module.threading, "Thread", InlineThread)
    sm._record(thumbnail_frame=b"thumb")

    rec_dir = tmp_path / "2026-06-09_12-34-56"
    assert analyzed == ([rec_dir] if expect_analysis else [])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"thumb"


def test_record_failure_resets_state_without_indexing_partial_recording(
    tmp_path,
    monkeypatch,
    state_module,
):
    camera = FailingRecordingCamera()
    inserted = []
    analyzed = []
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(state_module, "datetime", FixedDateTime)
    monkeypatch.setattr(state_module.CameraStateMachine, "_notify", lambda self, message: None)
    monkeypatch.setattr(state_module.CameraStateMachine, "_free_disk_space", lambda self: None)
    from catcam.recordings.analyzer import RecordingAnalyzer
    monkeypatch.setattr(RecordingAnalyzer, "analyze", lambda self, rec_dir: analyzed.append(rec_dir))
    monkeypatch.setattr(state_module.db, "insert_recording", lambda *args: inserted.append(args))

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    with sm._lock:
        sm._state = state_module.CameraState.RECORDING
        sm._viewer_count = 0

    sm._record(thumbnail_frame=b"thumb")

    assert sm.state == state_module.CameraState.MONITORING
    assert camera.recordings == [("video.mp4", 30, 5)]
    assert inserted == []
    assert analyzed == []


def test_start_manual_recording_transitions_and_records_in_background(
    tmp_path,
    monkeypatch,
    state_module,
):
    camera = FakeCamera()
    started = []
    recording_started = threading.Event()
    release_recording = threading.Event()

    def record_with_preroll(filepath, duration, pre_roll_seconds):
        started.append((Path(filepath).name, duration, pre_roll_seconds))
        recording_started.set()
        release_recording.wait(timeout=2)
        Path(filepath).write_bytes(b"video")

    camera.record_with_preroll = record_with_preroll
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(state_module, "datetime", FixedDateTime)
    monkeypatch.setattr(state_module.CameraStateMachine, "_notify", lambda self, message: None)
    monkeypatch.setattr(state_module.CameraStateMachine, "_free_disk_space", lambda self: None)
    from catcam.recordings.analyzer import RecordingAnalyzer
    monkeypatch.setattr(RecordingAnalyzer, "analyze", lambda self, rec_dir: None)

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )

    assert sm.start_manual_recording() is True

    try:
        assert recording_started.wait(timeout=2)
        assert sm.state == state_module.CameraState.RECORDING
        assert started == [("video.mp4", 30, 5)]
    finally:
        release_recording.set()
        assert sm._recording_thread is not None
        sm._recording_thread.join(timeout=2)


def test_start_manual_recording_rejects_when_already_recording(tmp_path, state_module):
    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    with sm._lock:
        sm._state = state_module.CameraState.RECORDING

    assert sm.start_manual_recording() is False


def test_monitoring_viewer_transition_keeps_detection_pipeline(tmp_path, monkeypatch, state_module):
    camera = FakeCamera()
    settings = FakeSettings()
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: settings)
    monkeypatch.setattr(state_module.time, "time", lambda: 100.0)

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    with sm._lock:
        sm._state = state_module.CameraState.MONITORING
        sm._viewer_count = 1
        sm._last_viewer_time = 100.0
        sm._last_viewer_heartbeat = 100.0
    sm._running = True

    def stop_after_first_sleep(seconds):
        sm._running = False

    monkeypatch.setattr(state_module.time, "sleep", stop_after_first_sleep)

    sm._monitor_loop()

    assert sm.state == state_module.CameraState.STREAMING
    assert camera.started_pipelines == [5]
    assert camera.stop_calls == 0


def test_monitor_loop_records_on_motion_and_resets_detection_baseline(
    tmp_path,
    monkeypatch,
    state_module,
):
    camera = FakeCamera()
    camera.frames = [b"a", b"b", b"c"]
    settings = FakeSettings()
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: settings)
    monkeypatch.setattr(state_module.time, "time", lambda: 100.0)

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    with sm._lock:
        sm._state = state_module.CameraState.MONITORING
        sm._viewer_count = 0
    sm._running = True

    detect_calls = []

    def detect(frame_a, frame_b, threshold, min_area, ignore_zones=None):
        detect_calls.append((frame_a, frame_b, threshold, min_area))
        return True

    sm._motion_detector.detect = detect

    previous_frames = []
    original_check_motion = sm._check_motion

    def check_motion(camera_arg, settings_arg, previous_frame):
        previous_frames.append(previous_frame)
        return original_check_motion(camera_arg, settings_arg, previous_frame)

    monkeypatch.setattr(sm, "_check_motion", check_motion)

    recordings = []

    def record(thumbnail_frame=None):
        recordings.append((sm.state, thumbnail_frame))
        with sm._lock:
            sm._set_state(state_module.CameraState.MONITORING)

    monkeypatch.setattr(sm, "_record", record)

    sleep_calls = 0

    def stop_after_second_sleep(seconds):
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 2:
            sm._running = False

    monkeypatch.setattr(state_module.time, "sleep", stop_after_second_sleep)

    sm._monitor_loop()

    assert recordings == [(state_module.CameraState.RECORDING, b"b")]
    assert previous_frames == [None, b"a", None]
    assert detect_calls == [(b"a", b"b", 25.0, 0.5)]
    assert camera.started_pipelines == [5, 5, 5]


def test_record_writes_a_small_thumbnail_beside_the_full_one(
    tmp_path,
    monkeypatch,
    state_module,
):
    """The list is served the small copy, so the trigger frame needs one too —
    otherwise every recording ships a 1920px frame until analysis promotes.

    The downscaling itself is covered in test_thumbnail_selection; this fixture
    runs against a stub cv2, so what it pins is the wiring: the trigger bytes go
    to the right path, and the full-resolution original is left alone for
    promotion to rank against.
    """
    from catcam.recordings.thumbnails import SMALL_THUMBNAIL_NAME

    written = []
    camera = FakeCamera()
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(state_module, "datetime", FixedDateTime)
    monkeypatch.setattr(state_module.CameraStateMachine, "_notify", lambda self, message: None)
    monkeypatch.setattr(state_module.CameraStateMachine, "_free_disk_space", lambda self: None)
    monkeypatch.setattr(
        state_module,
        "write_small_thumbnail",
        lambda jpeg, path: written.append((jpeg, path)) or True,
    )
    from catcam.recordings.analyzer import RecordingAnalyzer
    monkeypatch.setattr(RecordingAnalyzer, "analyze", lambda self, rec_dir: None)

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    sm._record(thumbnail_frame=b"trigger-jpeg-bytes")

    rec_dir = tmp_path / "2026-06-09_12-34-56"
    assert written == [(b"trigger-jpeg-bytes", rec_dir / SMALL_THUMBNAIL_NAME)]
    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-jpeg-bytes"


def test_record_survives_a_thumbnail_that_will_not_downscale(
    tmp_path,
    monkeypatch,
    state_module,
):
    """A frame that will not downscale costs the recording its small thumbnail
    and nothing else — the route falls back to the full-size one."""
    camera = FakeCamera()
    inserted = []
    monkeypatch.setattr(state_module, "get_camera", lambda: camera)
    monkeypatch.setattr(state_module, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(state_module, "datetime", FixedDateTime)
    monkeypatch.setattr(state_module.CameraStateMachine, "_notify", lambda self, message: None)
    monkeypatch.setattr(state_module.CameraStateMachine, "_free_disk_space", lambda self: None)
    monkeypatch.setattr(state_module.db, "insert_recording", lambda *args: inserted.append(args))
    from catcam.recordings.analyzer import RecordingAnalyzer
    monkeypatch.setattr(RecordingAnalyzer, "analyze", lambda self, rec_dir: None)

    def boom(_jpeg, _path):
        raise OSError("No space left on device")

    monkeypatch.setattr(state_module, "write_small_thumbnail", boom)

    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    sm._record(thumbnail_frame=b"trigger-jpeg-bytes")

    rec_dir = tmp_path / "2026-06-09_12-34-56"
    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-jpeg-bytes"
    assert (rec_dir / "video.mp4").exists()
    assert len(inserted) == 1


def test_check_motion_passes_ignore_zones_to_detector(tmp_path, state_module):
    settings = FakeSettings()
    settings.motion_ignore_zones = [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}]
    sm = state_module.CameraStateMachine(
        recordings_dir=str(tmp_path),
        db_path=tmp_path / "recordings.db",
    )
    seen = []
    sm._motion_detector.detect = lambda frame_a, frame_b, threshold, min_area, ignore_zones=None: (
        seen.append(ignore_zones) or False
    )

    sm._check_motion(FakeCamera(), settings, previous_frame=b"a")

    assert seen == [settings.motion_ignore_zones]
