import importlib
import sys
import types

import pytest

from tests.helpers import client_at, loopback_client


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

    def get_resource_summary(self, hours=24):
        return {
            "generated_at": "2026-06-12T10:00:00",
            "sample_count": 12,
            "windows": [],
            "assistant_digest": f"Resource baseline for {hours}h.",
        }

    def get_daily_resource_report(self, date=None):
        return {
            "date": date or "2026-06-12",
            "sample_count": 1440,
            "expected_samples": 1440,
            "coverage_percent": 100.0,
            "ntfy_digest": "Cat Cam daily resource report - 2026-06-12",
            "assistant_digest": "Daily resource report for 2026-06-12",
        }


def import_app_with_fakes(monkeypatch):
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True

    fake_state = types.ModuleType("catcam.state")
    fake_state.get_state_machine = lambda: FakeStateMachine()

    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    monkeypatch.setitem(sys.modules, "catcam.state", fake_state)
    # IPAllowlistMiddleware reads CATCAM_ALLOWED_NETWORKS when the app builds
    # its middleware stack. A developer with that exported would widen the
    # allowlist under test and mask the denial case, so clear it.
    monkeypatch.delenv("CATCAM_ALLOWED_NETWORKS", raising=False)
    for module_name in (
        "catcam.api.middleware",
        "catcam.app",
        "catcam.api.routes.status",
        "catcam.api.routes.resources",
        "catcam.api.routes.stream",
        "catcam.api.routes.recordings",
        "catcam.api.routes.settings",
    ):
        sys.modules.pop(module_name, None)
    import catcam

    if hasattr(catcam, "app"):
        delattr(catcam, "app")

    from catcam import app as main
    from catcam.api.routes import resources, status

    return main, resources, status


def test_status_includes_backward_compatible_fields_and_health(monkeypatch):
    main, _, status = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(status, "get_state_machine", lambda: FakeStateMachine())
    monkeypatch.setattr(status.db, "count_recordings", lambda: 2)
    monkeypatch.setattr(status, "get_settings", lambda: types.SimpleNamespace(inference_enabled=True))
    monkeypatch.setattr(status, "current_backend", lambda: "cpu")

    client = loopback_client(main.app)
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
        "inference_backend": "cpu",
        "upload": {"enabled": False},
    }


def test_status_counts_recordings_from_the_database(monkeypatch, tmp_path):
    """recording_count is a SELECT COUNT(*), not the length of every row loaded
    into Python: the live view polls /status every 2s and the index holds
    thousands of rows."""
    from catcam.recordings import repository as db

    main, _, status = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(status, "get_state_machine", lambda: FakeStateMachine())
    monkeypatch.setattr(status, "get_settings", lambda: types.SimpleNamespace(inference_enabled=False))
    db.close_db()
    db.init_db(tmp_path / "recordings.db")
    try:
        for n in range(3):
            db.insert_recording(f"2026-06-10_08-14-0{n}", f"2026-06-10 08:14:0{n}", 1, False)

        response = loopback_client(main.app).get("/status")

        assert response.status_code == 200
        assert response.json()["recording_count"] == 3
    finally:
        db.close_db()


@pytest.mark.parametrize(
    ("enabled", "loaded", "expected"),
    [(True, "edgetpu", "edgetpu"), (True, None, None), (False, "cpu", "disabled")],
)
def test_status_reports_inference_backend(monkeypatch, enabled, loaded, expected):
    main, _, status = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(status, "get_state_machine", lambda: FakeStateMachine())
    monkeypatch.setattr(status.db, "count_recordings", lambda: 0)
    monkeypatch.setattr(status, "get_settings", lambda: types.SimpleNamespace(inference_enabled=enabled))
    monkeypatch.setattr(status, "current_backend", lambda: loaded)

    response = loopback_client(main.app).get("/status")

    assert response.json()["inference_backend"] == expected


def test_resource_summary_endpoint_returns_digest(monkeypatch):
    main, resources, _ = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(resources, "get_state_machine", lambda: FakeStateMachine())

    client = loopback_client(main.app)
    response = client.get("/resources/summary?hours=12")

    assert response.status_code == 200
    assert response.json() == {
        "generated_at": "2026-06-12T10:00:00",
        "sample_count": 12,
        "windows": [],
        "assistant_digest": "Resource baseline for 12h.",
    }


def test_daily_resource_report_endpoint_returns_report(monkeypatch):
    main, resources, _ = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(resources, "get_state_machine", lambda: FakeStateMachine())

    client = loopback_client(main.app)
    response = client.get("/resources/daily-report?date=2026-06-11")

    assert response.status_code == 200
    assert response.json() == {
        "date": "2026-06-11",
        "sample_count": 1440,
        "expected_samples": 1440,
        "coverage_percent": 100.0,
        "ntfy_digest": "Cat Cam daily resource report - 2026-06-12",
        "assistant_digest": "Daily resource report for 2026-06-12",
    }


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
    for module_name in (
        "catcam.camera.service",
        "catcam.camera.outputs",
        "catcam.camera.audio",
        "catcam.camera.hardware",
        "catcam.camera",
    ):
        sys.modules.pop(module_name, None)
    try:
        return importlib.import_module("catcam.camera.audio")
    finally:
        sys.modules.pop("catcam.camera.audio", None)


def test_audio_availability_probe_is_cached_for_ttl(monkeypatch):
    camera = import_camera_with_fakes(monkeypatch)
    calls = []

    def probe():
        calls.append(1)
        return "hw:1,0" if len(calls) == 1 else None

    assert camera._cached_audio_device(now=100.0, probe=probe) == "hw:1,0"
    assert camera._cached_audio_device(now=129.9, probe=probe) == "hw:1,0"
    assert camera._cached_audio_device(now=130.1, probe=probe) is None
    assert calls == [1, 1]


def test_state_machine_get_health_builds_snapshot_inputs(monkeypatch, tmp_path):
    import catcam.monitoring

    fake_motion = types.ModuleType("motion")
    fake_motion.MotionDetector = lambda: object()

    fake_detection = types.ModuleType("detection")
    fake_detection.get_detector = lambda: None

    fake_camera = types.ModuleType("catcam.camera")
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
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.health", fake_health)
    monkeypatch.setattr(catcam.monitoring, "health", fake_health, raising=False)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    try:
        state = importlib.import_module("catcam.state.machine")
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
            # Sent with the Pi's offset so the browser can show it in its own zone.
            "last_recording_time": state.to_api("2026-06-10 08:14:00"),
            "recent_errors": [{"message": "low disk"}],
        }
    finally:
        sys.modules.pop("catcam.state.machine", None)
        sys.modules.pop("catcam.state", None)


def test_state_machine_records_resource_sample(monkeypatch, tmp_path):
    import catcam.monitoring
    import catcam.recordings

    fake_motion = types.ModuleType("motion")
    fake_motion.MotionDetector = lambda: object()

    fake_detection = types.ModuleType("detection")
    fake_detection.get_detector = lambda: None

    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True

    fake_cv2 = types.ModuleType("cv2")
    fake_psutil = types.ModuleType("psutil")

    inserted = []
    pruned = []

    fake_repository = types.ModuleType("repository")
    fake_repository.init_db = lambda path: None
    fake_repository.list_recordings = lambda limit=0, **kwargs: [{"timestamp": "2026-06-10 08:14:00"}]
    fake_repository.count_recordings = lambda: 1

    fake_resource_repository = types.ModuleType("resource_repository")
    fake_resource_repository.insert_resource_sample = inserted.append
    fake_resource_repository.prune_resource_samples = pruned.append

    fake_health = types.ModuleType("health")
    fake_health.recent_error_handler = types.SimpleNamespace(records=lambda: [])
    fake_health.build_health_snapshot = lambda **kwargs: {
        "cpu_percent": 12.5,
        "memory_percent": 44.0,
        "process_memory_mb": 333.0,
        "cpu_temp_c": 52.0,
        "disk_free_gb": 41.5,
    }

    fake_resource_monitor = types.ModuleType("resource_monitor")

    def build_resource_sample(**kwargs):
        return {
            "timestamp": kwargs["timestamp"],
            "mode": kwargs["mode"],
            "viewer_count": kwargs["viewer_count"],
            "recording_count": kwargs["recording_count"],
            "cpu_percent": kwargs["health"]["cpu_percent"],
            "load_1m": 0.1,
            "load_5m": 0.08,
            "load_15m": 0.05,
            "memory_percent": kwargs["health"]["memory_percent"],
            "process_memory_mb": kwargs["health"]["process_memory_mb"],
            "cpu_temp_c": kwargs["health"]["cpu_temp_c"],
            "disk_free_gb": kwargs["health"]["disk_free_gb"],
        }

    fake_resource_monitor.build_resource_sample = build_resource_sample
    fake_resource_monitor.build_daily_ntfy_digest = lambda report: ""
    fake_resource_monitor.build_daily_resource_report = lambda rows, date: {}
    fake_resource_monitor.build_resource_summary = lambda rows, generated_at, windows: {}

    monkeypatch.setitem(sys.modules, "motion", fake_motion)
    monkeypatch.setitem(sys.modules, "detection", fake_detection)
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.setitem(sys.modules, "catcam.recordings.repository", fake_repository)
    monkeypatch.setattr(catcam.recordings, "repository", fake_repository, raising=False)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.resource_repository", fake_resource_repository)
    monkeypatch.setattr(catcam.monitoring, "resource_repository", fake_resource_repository, raising=False)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.health", fake_health)
    monkeypatch.setattr(catcam.monitoring, "health", fake_health, raising=False)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.resources", fake_resource_monitor)
    monkeypatch.setattr(catcam.monitoring, "resources", fake_resource_monitor, raising=False)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    try:
        state = importlib.import_module("catcam.state.machine")
        sm = state.CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")

        now = 1_781_258_400.0
        expected_timestamp = state.datetime.fromtimestamp(now).isoformat(timespec="seconds")
        expected_cutoff = (
            state.datetime.fromtimestamp(now) - state.timedelta(days=7)
        ).isoformat(timespec="seconds")

        sm.record_resource_sample(now=now)

        assert inserted == [
            {
                "timestamp": expected_timestamp,
                "mode": "monitoring",
                "viewer_count": 0,
                "recording_count": 1,
                "cpu_percent": 12.5,
                "load_1m": 0.1,
                "load_5m": 0.08,
                "load_15m": 0.05,
                "memory_percent": 44.0,
                "process_memory_mb": 333.0,
                "cpu_temp_c": 52.0,
                "disk_free_gb": 41.5,
            }
        ]
        assert pruned == [expected_cutoff]
    finally:
        sys.modules.pop("catcam.state.machine", None)
        sys.modules.pop("catcam.state", None)


def test_resource_summary_windows_match_requested_range(monkeypatch):
    fake_motion = types.ModuleType("motion")
    fake_motion.MotionDetector = lambda: object()
    fake_detection = types.ModuleType("detection")
    fake_detection.get_detector = lambda: None
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_cv2 = types.ModuleType("cv2")
    fake_psutil = types.ModuleType("psutil")

    monkeypatch.setitem(sys.modules, "motion", fake_motion)
    monkeypatch.setitem(sys.modules, "detection", fake_detection)
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    try:
        state = importlib.import_module("catcam.state.machine")

        assert state._resource_summary_windows(1) == (("1h", 3600),)
        assert state._resource_summary_windows(24) == (("1h", 3600), ("24h", 86400))
        assert state._resource_summary_windows(168) == (("1h", 3600), ("7d", 604800))
    finally:
        sys.modules.pop("catcam.state.machine", None)
        sys.modules.pop("catcam.state", None)


def test_daily_resource_report_sends_once_after_configured_time(monkeypatch, tmp_path):
    import catcam.monitoring
    import catcam.recordings

    fake_motion = types.ModuleType("motion")
    fake_motion.MotionDetector = lambda: object()
    fake_detection = types.ModuleType("detection")
    fake_detection.get_detector = lambda: None
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True
    fake_cv2 = types.ModuleType("cv2")
    fake_psutil = types.ModuleType("psutil")

    fake_repository = types.ModuleType("repository")
    fake_repository.init_db = lambda path: None
    fake_repository.list_recordings = lambda limit=0, **kwargs: []

    fake_resource_repository = types.ModuleType("resource_repository")
    fake_resource_repository.list_resource_samples = lambda since=None: []

    fake_health = types.ModuleType("health")
    fake_health.recent_error_handler = types.SimpleNamespace(records=lambda: [])
    fake_health.build_health_snapshot = lambda **kwargs: {}

    fake_resource_monitor = types.ModuleType("resource_monitor")
    fake_resource_monitor.build_daily_ntfy_digest = lambda report: ""
    fake_resource_monitor.build_resource_sample = lambda **kwargs: {}
    fake_resource_monitor.build_resource_summary = lambda rows, generated_at, windows: {}
    fake_resource_monitor.build_daily_resource_report = lambda rows, date: {
        "date": date,
        "ntfy_digest": f"daily report {date}",
    }

    monkeypatch.setitem(sys.modules, "motion", fake_motion)
    monkeypatch.setitem(sys.modules, "detection", fake_detection)
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.setitem(sys.modules, "catcam.recordings.repository", fake_repository)
    monkeypatch.setattr(catcam.recordings, "repository", fake_repository, raising=False)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.resource_repository", fake_resource_repository)
    monkeypatch.setattr(catcam.monitoring, "resource_repository", fake_resource_repository, raising=False)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.health", fake_health)
    monkeypatch.setattr(catcam.monitoring, "health", fake_health, raising=False)
    monkeypatch.setitem(sys.modules, "catcam.monitoring.resources", fake_resource_monitor)
    monkeypatch.setattr(catcam.monitoring, "resources", fake_resource_monitor, raising=False)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    try:
        state = importlib.import_module("catcam.state.machine")
        settings = types.SimpleNamespace(
            notifications_enabled=True,
            ntfy_topic="catcam",
            daily_resource_report_enabled=True,
            daily_resource_report_time="21:30",
        )
        monkeypatch.setattr(state, "get_settings", lambda: settings)
        sm = state.CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")
        sent = []
        sm._notify = lambda message, title="Cat Cam", ignore_cooldown=False: sent.append(
            (message, title, ignore_cooldown)
        )

        sm.check_daily_resource_report(now=state.datetime(2026, 6, 12, 21, 29))
        sm.check_daily_resource_report(now=state.datetime(2026, 6, 12, 21, 30))
        sm.check_daily_resource_report(now=state.datetime(2026, 6, 12, 22, 0))

        assert sent == [("daily report 2026-06-12", "Cat Cam Daily Report", True)]
        assert sm._last_daily_resource_report_date == "2026-06-12"
    finally:
        sys.modules.pop("catcam.state.machine", None)
        sys.modules.pop("catcam.state", None)


def test_app_denies_clients_outside_the_allowlist(monkeypatch):
    main, _, status = import_app_with_fakes(monkeypatch)
    monkeypatch.setattr(status, "get_state_machine", lambda: FakeStateMachine())

    client = client_at(main.app, ("192.168.1.50", 4444))

    assert client.get("/status").status_code == 403


def test_capture_device_uses_plughw_so_stereo_only_mics_record_mono(monkeypatch):
    # A Blue Yeti only exposes stereo on hw:, so opening it as hw: with -c 1
    # fails. plughw: lets ALSA convert to the mono the recorder asks for.
    camera = import_camera_with_fakes(monkeypatch)
    arecord_l = (
        "**** List of CAPTURE Hardware Devices ****\n"
        "card 3: Microphone [Yeti Stereo Microphone], device 0: USB Audio [USB Audio]\n"
        "  Subdevices: 1/1\n"
    )
    monkeypatch.setattr(
        camera.subprocess,
        "run",
        lambda *args, **kwargs: types.SimpleNamespace(stdout=arecord_l),
    )

    assert camera._detect_capture_device() == "plughw:3,0"
