import pytest


@pytest.fixture(autouse=True)
def isolated_db():
    from catcam.recordings import repository

    repository.close_db()
    yield
    repository.close_db()


def sample(timestamp: str, cpu: float, memory: float, temp: float, disk: float, mode: str = "monitoring") -> dict:
    return {
        "timestamp": timestamp,
        "mode": mode,
        "viewer_count": 0,
        "recording_count": 2,
        "cpu_percent": cpu,
        "load_1m": cpu / 100,
        "load_5m": cpu / 120,
        "load_15m": cpu / 140,
        "memory_percent": memory,
        "process_memory_mb": 320.0,
        "cpu_temp_c": temp,
        "disk_free_gb": disk,
    }


def test_resource_samples_round_trip_and_prune(tmp_path):
    from catcam.monitoring import resource_repository
    from catcam.recordings import repository

    repository.init_db(tmp_path / "recordings.db")
    resource_repository.insert_resource_sample(sample("2026-06-12T10:00:00", cpu=5.0, memory=30.0, temp=45.0, disk=40.0))
    resource_repository.insert_resource_sample(sample("2026-06-12T10:01:00", cpu=9.0, memory=31.0, temp=46.0, disk=39.9, mode="recording"))

    rows = resource_repository.list_resource_samples(since="2026-06-12T10:00:30")

    assert rows == [
        {
            "timestamp": "2026-06-12T10:01:00",
            "mode": "recording",
            "viewer_count": 0,
            "recording_count": 2,
            "cpu_percent": 9.0,
            "load_1m": 0.09,
            "load_5m": 0.075,
            "load_15m": 0.06428571428571428,
            "memory_percent": 31.0,
            "process_memory_mb": 320.0,
            "cpu_temp_c": 46.0,
            "disk_free_gb": 39.9,
        }
    ]

    resource_repository.prune_resource_samples(before="2026-06-12T10:01:00")

    assert [row["timestamp"] for row in resource_repository.list_resource_samples()] == ["2026-06-12T10:01:00"]


def test_build_resource_summary_returns_digestible_windows():
    from catcam.monitoring import resources as resource_monitor

    rows = [
        sample("2026-06-12T09:10:00", cpu=4.0, memory=30.0, temp=44.0, disk=40.0),
        sample("2026-06-12T09:30:00", cpu=10.0, memory=32.0, temp=46.0, disk=39.8, mode="streaming"),
        sample("2026-06-12T09:50:00", cpu=16.0, memory=34.0, temp=50.0, disk=39.6, mode="recording"),
    ]

    summary = resource_monitor.build_resource_summary(
        rows,
        generated_at="2026-06-12T10:00:00",
        windows=(("1h", 3600),),
    )

    assert summary["generated_at"] == "2026-06-12T10:00:00"
    assert summary["sample_count"] == 3
    assert summary["windows"] == [
        {
            "label": "1h",
            "seconds": 3600,
            "sample_count": 3,
            "first_timestamp": "2026-06-12T09:10:00",
            "last_timestamp": "2026-06-12T09:50:00",
            "mode_counts": {"monitoring": 1, "streaming": 1, "recording": 1},
            "viewer_count": {"avg": 0.0, "max": 0},
            "cpu_percent": {"avg": 10.0, "max": 16.0},
            "load_1m": {"avg": 0.1, "max": 0.16},
            "memory_percent": {"avg": 32.0, "max": 34.0},
            "process_memory_mb": {"avg": 320.0, "max": 320.0},
            "cpu_temp_c": {"avg": 46.7, "max": 50.0},
            "disk_free_gb": {"latest": 39.6, "min": 39.6},
        }
    ]
    assert "Resource baseline for 1h" in summary["assistant_digest"]
    assert "CPU avg 10.0%, peak 16.0%" in summary["assistant_digest"]
    assert "Modes: monitoring 1, recording 1, streaming 1." in summary["assistant_digest"]


def test_build_resource_summary_handles_empty_data():
    from catcam.monitoring import resources as resource_monitor

    summary = resource_monitor.build_resource_summary([], generated_at="2026-06-12T10:00:00")

    assert summary["sample_count"] == 0
    assert summary["windows"] == []
    assert summary["assistant_digest"] == "No resource samples have been collected yet."


def test_build_daily_resource_report_is_digestible():
    from catcam.monitoring import resources as resource_monitor

    rows = [
        sample("2026-06-12T00:00:00", cpu=4.0, memory=30.0, temp=44.0, disk=40.0),
        sample("2026-06-12T12:00:00", cpu=8.0, memory=32.0, temp=48.0, disk=39.5, mode="streaming"),
        sample("2026-06-12T23:59:00", cpu=12.0, memory=34.0, temp=52.0, disk=39.0, mode="recording"),
    ]

    report = resource_monitor.build_daily_resource_report(rows, date="2026-06-12")

    assert report["date"] == "2026-06-12"
    assert report["sample_count"] == 3
    assert report["expected_samples"] == 1440
    assert report["coverage_percent"] == 0.2
    assert report["mode_counts"] == {"monitoring": 1, "recording": 1, "streaming": 1}
    assert report["cpu_percent"] == {"avg": 8.0, "max": 12.0}
    assert report["memory_percent"] == {"avg": 32.0, "max": 34.0}
    assert report["process_memory_mb"] == {"avg": 320.0, "max": 320.0}
    assert report["cpu_temp_c"] == {"avg": 48.0, "max": 52.0}
    assert report["disk_free_gb"] == {"start": 40.0, "end": 39.0, "min": 39.0, "delta": -1.0}
    assert report["warnings"] == ["Low sample coverage: 0.2%"]
    assert "Daily resource report for 2026-06-12" in report["assistant_digest"]
    assert "CPU avg 8.0%, peak 12.0%" in report["assistant_digest"]


def test_daily_ntfy_digest_stays_short():
    from catcam.monitoring import resources as resource_monitor

    report = {
        "date": "2026-06-12",
        "sample_count": 1440,
        "expected_samples": 1440,
        "coverage_percent": 100.0,
        "mode_counts": {"monitoring": 1400, "recording": 20, "streaming": 20},
        "cpu_percent": {"avg": 4.2, "max": 18.9},
        "memory_percent": {"avg": 31.0, "max": 36.4},
        "cpu_temp_c": {"avg": 46.8, "max": 55.2},
        "disk_free_gb": {"start": 41.2, "end": 40.8, "min": 40.8, "delta": -0.4},
        "warnings": [],
    }

    digest = resource_monitor.build_daily_ntfy_digest(report)

    assert digest == "\n".join(
        [
            "Cat Cam daily resource report - 2026-06-12",
            "CPU 4.2% avg / 18.9% peak",
            "Mem 31.0% avg / 36.4% peak",
            "Temp 46.8 C avg / 55.2 C peak",
            "Disk 41.2 GB -> 40.8 GB (min 40.8 GB)",
            "Samples 1440/1440 (100.0%)",
            "Modes: monitoring 1400, recording 20, streaming 20",
        ]
    )
    assert len(digest) < 320
