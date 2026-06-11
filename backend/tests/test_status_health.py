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
            "memory_percent": 41.0,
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
    fake_camera = types.ModuleType("camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True

    fake_state = types.ModuleType("state")
    fake_state.get_state_machine = lambda: FakeStateMachine()

    monkeypatch.setitem(sys.modules, "camera", fake_camera)
    monkeypatch.setitem(sys.modules, "state", fake_state)
    sys.modules.pop("main", None)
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
            "memory_percent": 41.0,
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
