from __future__ import annotations

import os
from collections import Counter
from datetime import datetime, timedelta
from statistics import mean
from typing import Iterable


DEFAULT_WINDOWS = (("1h", 3600), ("24h", 86400), ("7d", 604800))


def _round(value: float | int | None, digits: int = 1) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _avg_max(rows: list[dict], key: str, digits: int = 1) -> dict[str, float | None]:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    if not values:
        return {"avg": None, "max": None}
    return {"avg": _round(mean(values), digits), "max": _round(max(values), digits)}


def _latest_min(rows: list[dict], key: str) -> dict[str, float | None]:
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    if not values:
        return {"latest": None, "min": None}
    latest = next((row.get(key) for row in reversed(rows) if row.get(key) is not None), None)
    return {"latest": _round(latest), "min": _round(min(values))}


def _viewer_stats(rows: list[dict]) -> dict[str, float | int | None]:
    values = [int(row["viewer_count"]) for row in rows if row.get("viewer_count") is not None]
    if not values:
        return {"avg": None, "max": None}
    return {"avg": _round(mean(values)), "max": max(values)}


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _format_metric(value: float | int | None, suffix: str = "") -> str:
    if value is None:
        return "unknown"
    return f"{float(value):.1f}{suffix}"


def _window_summary(label: str, seconds: int, rows: list[dict]) -> dict:
    mode_counts = dict(sorted(Counter(str(row["mode"]) for row in rows).items()))
    return {
        "label": label,
        "seconds": seconds,
        "sample_count": len(rows),
        "first_timestamp": rows[0]["timestamp"],
        "last_timestamp": rows[-1]["timestamp"],
        "mode_counts": mode_counts,
        "viewer_count": _viewer_stats(rows),
        "cpu_percent": _avg_max(rows, "cpu_percent"),
        "load_1m": _avg_max(rows, "load_1m", digits=2),
        "memory_percent": _avg_max(rows, "memory_percent"),
        "process_memory_mb": _avg_max(rows, "process_memory_mb"),
        "cpu_temp_c": _avg_max(rows, "cpu_temp_c"),
        "disk_free_gb": _latest_min(rows, "disk_free_gb"),
    }


def _assistant_digest(windows: list[dict]) -> str:
    if not windows:
        return "No resource samples have been collected yet."

    window = windows[-1]
    mode_counts = ", ".join(f"{mode} {count}" for mode, count in window["mode_counts"].items())
    return "\n".join(
        [
            f"Resource baseline for {window['label']} from {window['first_timestamp']} to {window['last_timestamp']} "
            f"using {window['sample_count']} samples.",
            f"CPU avg {_format_metric(window['cpu_percent']['avg'], '%')}, "
            f"peak {_format_metric(window['cpu_percent']['max'], '%')}; "
            f"load avg {_format_metric(window['load_1m']['avg'])}, peak {_format_metric(window['load_1m']['max'])}.",
            f"Memory avg {_format_metric(window['memory_percent']['avg'], '%')}, "
            f"peak {_format_metric(window['memory_percent']['max'], '%')}; "
            f"process RSS avg {_format_metric(window['process_memory_mb']['avg'], ' MB')}, "
            f"peak {_format_metric(window['process_memory_mb']['max'], ' MB')}.",
            f"Temperature avg {_format_metric(window['cpu_temp_c']['avg'], ' C')}, "
            f"peak {_format_metric(window['cpu_temp_c']['max'], ' C')}; "
            f"disk free latest {_format_metric(window['disk_free_gb']['latest'], ' GB')}, "
            f"minimum {_format_metric(window['disk_free_gb']['min'], ' GB')}.",
            f"Modes: {mode_counts or 'unknown'}. Max viewers {window['viewer_count']['max']}.",
        ]
    )


def build_resource_summary(
    rows: Iterable[dict],
    generated_at: str,
    windows: tuple[tuple[str, int], ...] = DEFAULT_WINDOWS,
) -> dict:
    ordered_rows = sorted(rows, key=lambda row: row["timestamp"])
    if not ordered_rows:
        return {
            "generated_at": generated_at,
            "sample_count": 0,
            "windows": [],
            "assistant_digest": "No resource samples have been collected yet.",
        }

    generated = _parse_timestamp(generated_at)
    summaries = []
    for label, seconds in windows:
        cutoff = generated - timedelta(seconds=seconds)
        window_rows = [row for row in ordered_rows if _parse_timestamp(row["timestamp"]) >= cutoff]
        if window_rows:
            summaries.append(_window_summary(label, seconds, window_rows))

    return {
        "generated_at": generated_at,
        "sample_count": len(ordered_rows),
        "windows": summaries,
        "assistant_digest": _assistant_digest(summaries),
    }


def load_average() -> tuple[float | None, float | None, float | None]:
    try:
        one, five, fifteen = os.getloadavg()
    except (AttributeError, OSError):
        return None, None, None
    return _round(one, 2), _round(five, 2), _round(fifteen, 2)


def build_resource_sample(
    timestamp: str,
    mode: str,
    viewer_count: int,
    recording_count: int,
    health: dict,
) -> dict:
    load_1m, load_5m, load_15m = load_average()
    return {
        "timestamp": timestamp,
        "mode": mode,
        "viewer_count": viewer_count,
        "recording_count": recording_count,
        "cpu_percent": health.get("cpu_percent"),
        "load_1m": load_1m,
        "load_5m": load_5m,
        "load_15m": load_15m,
        "memory_percent": health.get("memory_percent"),
        "process_memory_mb": health.get("process_memory_mb"),
        "cpu_temp_c": health.get("cpu_temp_c"),
        "disk_free_gb": health.get("disk_free_gb"),
    }
