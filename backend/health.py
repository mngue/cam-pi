import logging
import shutil
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

if not hasattr(psutil, "sensors_temperatures"):
    psutil.sensors_temperatures = lambda: {}


def _round_or_none(value: float | int | None, digits: int = 1) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _cpu_temp_c() -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None

    for key in ("cpu_thermal", "coretemp"):
        entries = temps.get(key)
        if entries:
            current = getattr(entries[0], "current", None)
            return _round_or_none(current)
    for entries in temps.values():
        if entries:
            current = getattr(entries[0], "current", None)
            return _round_or_none(current)
    return None


def build_health_snapshot(
    recordings_dir: Path,
    started_at: float,
    now: float,
    audio_available: bool,
    last_recording_time: str | None,
    recent_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    process = psutil.Process()
    memory = process.memory_info()
    system_memory = psutil.virtual_memory()
    disk = shutil.disk_usage(recordings_dir)

    return {
        "cpu_percent": _round_or_none(psutil.cpu_percent(interval=None)),
        "memory_percent": _round_or_none(system_memory.percent),
        "process_memory_mb": _round_or_none(memory.rss / 1_048_576),
        "cpu_temp_c": _cpu_temp_c(),
        "disk_free_gb": _round_or_none(disk.free / 1_073_741_824),
        "disk_total_gb": _round_or_none(disk.total / 1_073_741_824),
        "backend_uptime_seconds": max(0, int(now - started_at)),
        "audio_available": audio_available,
        "last_recording_time": last_recording_time,
        "recent_errors": recent_errors,
    }


class RecentErrorLogHandler(logging.Handler):
    def __init__(self, capacity: int = 5):
        super().__init__(level=logging.WARNING)
        self._records: deque[dict[str, str]] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord):
        if record.levelno < logging.WARNING:
            return
        with self._lock:
            self._records.append(
                {
                    "timestamp": datetime.fromtimestamp(record.created).isoformat(timespec="seconds"),
                    "level": record.levelname,
                    "logger": record.name,
                    "message": record.getMessage(),
                }
            )

    def records(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self._records)


recent_error_handler = RecentErrorLogHandler()
