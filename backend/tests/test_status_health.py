import importlib
import sys
import types

from fastapi.testclient import TestClient


class FakeStateValue:
    value = "monitoring"


class FakeStateMachine:
    state = FakeStateValue()
    viewer_count = 0

    def get_recordings(self, limit=0, before=None, after=None, subject=None):
        if limit == 1:
            return [{"timestamp": "2026-06-10 08:14:00"}]
        return [{"id": "one"}, {"id": "two"}]

    def get_health(self):
        return {
            "cpu_percent": 18.2,
            "cpu_count": 4,
            "cpu_physical_count": 4,
            "cpu_freq_mhz": 1500.0,
            "cpu_model": "Cortex-A76",
            "pi_model": "Raspberry Pi 5 Model B Rev 1.0",
            "memory_percent": 41.0,
            "memory_total_gb": 8.0,
            "process_memory_mb": 326.0,
            "cpu_temp_c": None,
            "disk_free_gb": 42.0,
            "disk_total_gb": 128.0,
            "backend_uptime_seconds": 150,
            "audio_available": True,
            "last_recording_time": "2026-06-10 08:14:00",
            "recent_errors": [],
        }


def test_status_includes_backward_compatible_fields_and_health(monkeypatch):
    previous_main = sys.modules.pop("main", None)
    fake_camera = types.ModuleType("camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True

    fake_state = types.ModuleType("state")
    fake_state.get_state_machine = lambda: FakeStateMachine()

    monkeypatch.setitem(sys.modules, "camera", fake_camera)
    monkeypatch.setitem(sys.modules, "state", fake_state)
    try:
        main = importlib.import_module("main")

        client = TestClient(main.app)
        response = client.get("/status")

        assert response.status_code == 200
        assert response.json() == {
            "mode": "monitoring",
            "viewer_count": 0,
            "recording_count": 2,
            "health": {
                "cpu_percent": 18.2,
                "cpu_count": 4,
                "cpu_physical_count": 4,
                "cpu_freq_mhz": 1500.0,
                "cpu_model": "Cortex-A76",
                "pi_model": "Raspberry Pi 5 Model B Rev 1.0",
                "memory_percent": 41.0,
                "memory_total_gb": 8.0,
                "process_memory_mb": 326.0,
                "cpu_temp_c": None,
                "disk_free_gb": 42.0,
                "disk_total_gb": 128.0,
                "backend_uptime_seconds": 150,
                "audio_available": True,
                "last_recording_time": "2026-06-10 08:14:00",
                "recent_errors": [],
            },
        }
    finally:
        sys.modules.pop("main", None)
        if previous_main is not None:
            sys.modules["main"] = previous_main


def import_camera_with_fakes(monkeypatch):
    fake_prctl = types.ModuleType("prctl")
    fake_prctl.set_pdeathsig = lambda sig: None

    fake_picamera2 = types.ModuleType("picamera2")
    fake_picamera2.Picamera2 = object

    fake_encoders = types.ModuleType("picamera2.encoders")
    fake_encoders.H264Encoder = object

    fake_outputs = types.ModuleType("picamera2.outputs")
    fake_outputs.CircularOutput2 = object
    fake_outputs.FfmpegOutput = object

    monkeypatch.setitem(sys.modules, "prctl", fake_prctl)
    monkeypatch.setitem(sys.modules, "picamera2", fake_picamera2)
    monkeypatch.setitem(sys.modules, "picamera2.encoders", fake_encoders)
    monkeypatch.setitem(sys.modules, "picamera2.outputs", fake_outputs)
    sys.modules.pop("camera", None)
    try:
        return importlib.import_module("camera")
    finally:
        sys.modules.pop("camera", None)


def test_audio_availability_probe_is_cached_for_ttl(monkeypatch):
    camera = import_camera_with_fakes(monkeypatch)
    calls = []

    def probe(device):
        calls.append(device)
        return len(calls) == 1

    assert camera._cached_audio_available(now=100.0, probe=probe) is True
    assert camera._cached_audio_available(now=129.9, probe=probe) is True
    assert camera._cached_audio_available(now=130.1, probe=probe) is False
    assert calls == [camera.AUDIO_DEVICE, camera.AUDIO_DEVICE]


def test_state_machine_get_health_builds_snapshot_inputs(monkeypatch, tmp_path):
    fake_motion = types.ModuleType("motion")
    fake_motion.MotionDetector = lambda: object()

    fake_detection = types.ModuleType("detection")
    fake_detection.get_detector = lambda: None

    fake_camera = types.ModuleType("camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True

    fake_cv2 = types.ModuleType("cv2")

    fake_psutil = types.ModuleType("psutil")

    captured = {}

    class FakeRecentErrorHandler:
        def records(self):
            return [{"message": "low disk"}]

    fake_health = types.ModuleType("health")
    fake_health.recent_error_handler = FakeRecentErrorHandler()

    def build_health_snapshot(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    fake_health.build_health_snapshot = build_health_snapshot

    monkeypatch.setitem(sys.modules, "motion", fake_motion)
    monkeypatch.setitem(sys.modules, "detection", fake_detection)
    monkeypatch.setitem(sys.modules, "camera", fake_camera)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.setitem(sys.modules, "health", fake_health)
    sys.modules.pop("state", None)
    try:
        state = importlib.import_module("state")
        monkeypatch.setattr(state.time, "time", lambda: 250.0)
        sm = state.CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")
        sm._started_at = 100.0
        sm.get_recordings = lambda limit=0, **kwargs: [{"timestamp": "2026-06-10 08:14:00"}]

        assert sm.get_health() == {"ok": True}
        assert captured == {
            "recordings_dir": tmp_path,
            "started_at": 100.0,
            "now": 250.0,
            "audio_available": True,
            "last_recording_time": "2026-06-10 08:14:00",
            "recent_errors": [{"message": "low disk"}],
        }
    finally:
        sys.modules.pop("state", None)
