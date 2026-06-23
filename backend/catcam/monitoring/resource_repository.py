from __future__ import annotations

from catcam.recordings.repository import _lock, _require_conn


def insert_resource_sample(sample: dict) -> None:
    with _lock:
        _require_conn().execute(
            """
            INSERT INTO resource_samples (
              timestamp, mode, viewer_count, recording_count, cpu_percent,
              load_1m, load_5m, load_15m, memory_percent, process_memory_mb,
              cpu_temp_c, disk_free_gb
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sample["timestamp"],
                sample["mode"],
                int(sample["viewer_count"]),
                int(sample["recording_count"]),
                sample.get("cpu_percent"),
                sample.get("load_1m"),
                sample.get("load_5m"),
                sample.get("load_15m"),
                sample.get("memory_percent"),
                sample.get("process_memory_mb"),
                sample.get("cpu_temp_c"),
                sample.get("disk_free_gb"),
            ),
        )


def list_resource_samples(since: str | None = None, limit: int = 0) -> list[dict]:
    sql = (
        "SELECT timestamp, mode, viewer_count, recording_count, cpu_percent, "
        "load_1m, load_5m, load_15m, memory_percent, process_memory_mb, "
        "cpu_temp_c, disk_free_gb FROM resource_samples"
    )
    params: list[object] = []
    if since:
        sql += " WHERE timestamp >= ?"
        params.append(since)
    sql += " ORDER BY timestamp ASC"
    if limit > 0:
        sql += " LIMIT ?"
        params.append(limit)

    with _lock:
        rows = _require_conn().execute(sql, params).fetchall()
        return [dict(row) for row in rows]


def prune_resource_samples(before: str) -> None:
    with _lock:
        _require_conn().execute("DELETE FROM resource_samples WHERE timestamp < ?", (before,))
