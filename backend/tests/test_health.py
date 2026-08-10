import logging
import types

import pytest


@pytest.fixture(autouse=True)
def isolated_proc_files(monkeypatch, tmp_path):
    """Point the /proc reads at paths that do not exist.

    Without this the snapshot reflects whatever machine the suite runs on:
    on a Pi, /proc/cpuinfo and /proc/device-tree/model are real files, so
    assertions about missing hardware data fail. Tests that care about the
    values override these paths themselves.
    """
    monkeypatch.setattr("catcam.monitoring.health.PI_MODEL_PATH", tmp_path / "absent-model")
    monkeypatch.setattr("catcam.monitoring.health.CPUINFO_PATH", tmp_path / "absent-cpuinfo")


class FakeProcess:
    def __init__(self, rss=326 * 1_048_576):
        self._rss = rss

    def memory_info(self):
        return types.SimpleNamespace(rss=self._rss)


def test_build_health_snapshot_formats_values(monkeypatch, tmp_path):
    from catcam.monitoring import health

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: 18.234)
    monkeypatch.setattr(
        health.psutil,
        "virtual_memory",
        lambda: types.SimpleNamespace(percent=41.02, total=8 * 1_073_741_824),
    )
    monkeypatch.setattr(health.psutil, "cpu_count", lambda logical=True: 4 if logical else 2)
    monkeypatch.setattr(health.psutil, "cpu_freq", lambda: types.SimpleNamespace(current=1500.0))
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
    pi_model_path = tmp_path / "model"
    pi_model_path.write_text("Raspberry Pi 5 Model B Rev 1.0\x00")
    monkeypatch.setattr(health, "PI_MODEL_PATH", pi_model_path)
    cpuinfo_path = tmp_path / "cpuinfo"
    cpuinfo_path.write_text("Hardware\t: BCM2712\nModel name\t: Cortex-A76\n")
    monkeypatch.setattr(health, "CPUINFO_PATH", cpuinfo_path)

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
        "cpu_count": 4,
        "cpu_physical_count": 2,
        "cpu_freq_mhz": 1500.0,
        "cpu_model": "Cortex-A76",
        "pi_model": "Raspberry Pi 5 Model B Rev 1.0",
        "memory_percent": 41.0,
        "memory_total_gb": 8.0,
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
    from catcam.monitoring import health

    monkeypatch.setattr(health.psutil, "cpu_percent", lambda interval=None: 0.0)
    monkeypatch.setattr(health.psutil, "virtual_memory", lambda: types.SimpleNamespace(percent=0.0, total=0))
    monkeypatch.setattr(health.psutil, "cpu_count", lambda logical=True: 0)
    monkeypatch.setattr(health.psutil, "cpu_freq", lambda: None)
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
    assert snapshot["cpu_freq_mhz"] is None
    assert snapshot["cpu_model"] is None
    assert snapshot["pi_model"] is None
    assert snapshot["audio_available"] is False
    assert snapshot["last_recording_time"] is None


def test_build_health_snapshot_falls_back_when_system_probes_fail(monkeypatch, tmp_path):
    from catcam.monitoring import health

    def fail(*args, **kwargs):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(health.psutil, "cpu_percent", fail)
    monkeypatch.setattr(health.psutil, "virtual_memory", fail)
    monkeypatch.setattr(health.psutil, "cpu_count", fail)
    monkeypatch.setattr(health.psutil, "cpu_freq", fail)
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
        "cpu_count": None,
        "cpu_physical_count": None,
        "cpu_freq_mhz": None,
        "cpu_model": None,
        "pi_model": None,
        "memory_percent": None,
        "memory_total_gb": None,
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
    from catcam.monitoring import health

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
    monkeypatch.setattr(
        health.psutil,
        "virtual_memory",
        lambda: types.SimpleNamespace(percent=BrokenValue(), total=BrokenValue()),
    )
    monkeypatch.setattr(health.psutil, "cpu_count", lambda logical=True: BrokenValue())
    monkeypatch.setattr(health.psutil, "cpu_freq", lambda: types.SimpleNamespace(current=BrokenValue()))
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
    assert snapshot["cpu_count"] is None
    assert snapshot["cpu_physical_count"] is None
    assert snapshot["cpu_freq_mhz"] is None
    assert snapshot["cpu_model"] is None
    assert snapshot["pi_model"] is None
    assert snapshot["memory_percent"] is None
    assert snapshot["memory_total_gb"] is None
    assert snapshot["process_memory_mb"] is None
    assert snapshot["cpu_temp_c"] is None
    assert snapshot["disk_free_gb"] is None
    assert snapshot["disk_total_gb"] is None


def test_recent_error_log_handler_keeps_latest_records():
    from catcam.monitoring import health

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
