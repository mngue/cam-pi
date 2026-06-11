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
    try:
        return round(float(value), digits)
    except Exception:
        return None


def _getattr_or_none(value: Any, attr: str) -> Any | None:
    try:
        return getattr(value, attr, None)
    except Exception:
        return None


def _bytes_to_gb(value: float | int | None) -> float | None:
    if value is None:
        return None
    try:
        return _round_or_none(value / 1_073_741_824)
    except Exception:
        return None


def _cpu_percent() -> float | None:
    try:
        return _round_or_none(psutil.cpu_percent(interval=None))
    except Exception:
        return None


def _memory_percent() -> float | None:
    try:
        return _round_or_none(_getattr_or_none(psutil.virtual_memory(), "percent"))
    except Exception:
        return None


def _process_memory_mb() -> float | None:
    try:
        memory = psutil.Process().memory_info()
        rss = _getattr_or_none(memory, "rss")
        if rss is None:
            return None
        return _round_or_none(rss / 1_048_576)
    except Exception:
        return None


def _cpu_temp_c() -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None

    for key in ("cpu_thermal", "coretemp"):
        entries = temps.get(key)
        if entries:
            current = _getattr_or_none(entries[0], "current")
            return _round_or_none(current)
    for entries in temps.values():
        if entries:
            current = _getattr_or_none(entries[0], "current")
            return _round_or_none(current)
    return None


def _disk_usage_gb(recordings_dir: Path) -> tuple[float | None, float | None]:
    try:
        disk = shutil.disk_usage(recordings_dir)
    except Exception:
        return None, None
    return _bytes_to_gb(_getattr_or_none(disk, "free")), _bytes_to_gb(_getattr_or_none(disk, "total"))


def build_health_snapshot(
    recordings_dir: Path,
    started_at: float,
    now: float,
    audio_available: bool,
    last_recording_time: str | None,
    recent_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    disk_free_gb, disk_total_gb = _disk_usage_gb(recordings_dir)

    return {
        "cpu_percent": _cpu_percent(),
        "memory_percent": _memory_percent(),
        "process_memory_mb": _process_memory_mb(),
        "cpu_temp_c": _cpu_temp_c(),
        "disk_free_gb": disk_free_gb,
        "disk_total_gb": disk_total_gb,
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
