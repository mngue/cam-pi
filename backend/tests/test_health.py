import logging
import types


class FakeProcess:
    def __init__(self, rss=326 * 1_048_576):
        self._rss = rss

    def memory_info(self):
        return types.SimpleNamespace(rss=self._rss)


def test_build_health_snapshot_formats_values(monkeypatch, tmp_path):
    import health

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: 18.234)
    monkeypatch.setattr(health.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=41.02))
    monkeypatch.setattr(health.psutil, "Process", lambda: FakeProcess())
    monkeypatch.setattr(
        health.psutil,
        "sensors_temperatures",
        lambda: {"cpu_thermal": [types.SimpleNamespace(current=58.18)]},
    )
    monkeypatch.setattr(
        health.shutil,
        "disk_usage",
        lambda path: types.SimpleNamespace(
            total=128 * 1_073_741_824,
            used=86 * 1_073_741_824,
            free=42 * 1_073_741_824,
        ),
    )

    snapshot = health.build_health_snapshot(
        recordings_dir=tmp_path,
        started_at=100.0,
        now=250.0,
        audio_available=True,
        last_recording_time="2026-06-10 08:14:00",
        recent_errors=[],
    )

    assert snapshot == {
        "cpu_percent": 18.2,
        "memory_percent": 41.0,
        "process_memory_mb": 326.0,
        "cpu_temp_c": 58.2,
        "disk_free_gb": 42.0,
        "disk_total_gb": 128.0,
        "backend_uptime_seconds": 150,
        "audio_available": True,
        "last_recording_time": "2026-06-10 08:14:00",
        "recent_errors": [],
    }


def test_build_health_snapshot_allows_missing_temperature(monkeypatch, tmp_path):
    import health

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: 0.0)
    monkeypatch.setattr(health.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=0.0))
    monkeypatch.setattr(health.psutil, "Process", lambda: FakeProcess(rss=0))
    monkeypatch.setattr(health.psutil, "sensors_temperatures", lambda: {})
    monkeypatch.setattr(
        health.shutil,
        "disk_usage",
        lambda path: types.SimpleNamespace(total=0, used=0, free=0),
    )

    snapshot = health.build_health_snapshot(
        recordings_dir=tmp_path,
        started_at=10.0,
        now=10.0,
        audio_available=False,
        last_recording_time=None,
        recent_errors=[],
    )

    assert snapshot["cpu_temp_c"] is None
    assert snapshot["audio_available"] is False
    assert snapshot["last_recording_time"] is None


def test_build_health_snapshot_falls_back_when_system_probes_fail(monkeypatch, tmp_path):
    import health

    def fail(*args, **kwargs):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(health.psutil, "cpu_percent", fail)
    monkeypatch.setattr(health.psutil, "virtual_memory", fail)
    monkeypatch.setattr(health.psutil, "Process", fail)
    monkeypatch.setattr(health.psutil, "sensors_temperatures", fail)
    monkeypatch.setattr(health.shutil, "disk_usage", fail)

    recent_errors = [{"message": "audio buffer restarted"}]
    snapshot = health.build_health_snapshot(
        recordings_dir=tmp_path,
        started_at=100.0,
        now=250.0,
        audio_available=True,
        last_recording_time="2026-06-10 08:14:00",
        recent_errors=recent_errors,
    )

    assert snapshot == {
        "cpu_percent": None,
        "memory_percent": None,
        "process_memory_mb": None,
        "cpu_temp_c": None,
        "disk_free_gb": None,
        "disk_total_gb": None,
        "backend_uptime_seconds": 150,
        "audio_available": True,
        "last_recording_time": "2026-06-10 08:14:00",
        "recent_errors": recent_errors,
    }


def test_build_health_snapshot_falls_back_when_probe_values_are_unreadable(monkeypatch, tmp_path):
    import health

    class BrokenValue:
        @property
        def value(self):
            raise RuntimeError("value failed")

    class BrokenProcess:
        def memory_info(self):
            return types.SimpleNamespace(rss=BrokenValue())

    class BrokenDisk:
        @property
        def free(self):
            raise RuntimeError("free failed")

        @property
        def total(self):
            raise RuntimeError("total failed")

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: BrokenValue())
    monkeypatch.setattr(health.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=BrokenValue()))
    monkeypatch.setattr(health.psutil, "Process", lambda: BrokenProcess())
    monkeypatch.setattr(
        health.psutil,
        "sensors_temperatures",
        lambda: {"cpu_thermal": [types.SimpleNamespace(current=BrokenValue())]},
    )
    monkeypatch.setattr(health.shutil, "disk_usage", lambda path: BrokenDisk())

    snapshot = health.build_health_snapshot(
        recordings_dir=tmp_path,
        started_at=100.0,
        now=250.0,
        audio_available=False,
        last_recording_time=None,
        recent_errors=[],
    )

    assert snapshot["cpu_percent"] is None
    assert snapshot["memory_percent"] is None
    assert snapshot["process_memory_mb"] is None
    assert snapshot["cpu_temp_c"] is None
    assert snapshot["disk_free_gb"] is None
    assert snapshot["disk_total_gb"] is None


def test_recent_error_log_handler_keeps_latest_records():
    import health

    handler = health.RecentErrorLogHandler(capacity=2)
    logger = logging.getLogger("test-health-buffer")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    logger.info("ignored")
    logger.warning("first")
    logger.error("second")
    logger.warning("third")

    records = handler.records()
    assert [record["message"] for record in records] == ["second", "third"]
    assert [record["level"] for record in records] == ["ERROR", "WARNING"]
    assert all("timestamp" in record for record in records)
