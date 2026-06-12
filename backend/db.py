"""SQLite index of recordings + detection metadata.

The DB lives next to the recordings directory and is the authoritative source
for the recordings list. Videos, thumbnails, and detection frame JPEGs stay on
disk; only metadata is stored here.

Per-Pi: each Pi runs its own backend with its own recordings.db. There is no
cross-node sync.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
  id            TEXT PRIMARY KEY,
  timestamp     TEXT NOT NULL,
  size          INTEGER NOT NULL,
  has_thumbnail INTEGER NOT NULL DEFAULT 0,
  analyzed      INTEGER NOT NULL DEFAULT 0,
  has_human     INTEGER NOT NULL DEFAULT 0,
  has_cat       INTEGER NOT NULL DEFAULT 0,
  analyzed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_rec_ts       ON recordings(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_rec_cat_ts   ON recordings(has_cat, timestamp DESC) WHERE has_cat = 1;
CREATE INDEX IF NOT EXISTS idx_rec_human_ts ON recordings(has_human, timestamp DESC) WHERE has_human = 1;

CREATE TABLE IF NOT EXISTS detection_frames (
  recording_id  TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
  frame_index   INTEGER NOT NULL,
  timestamp_sec REAL NOT NULL,
  thumbnail     TEXT NOT NULL,
  PRIMARY KEY (recording_id, frame_index)
);

CREATE TABLE IF NOT EXISTS detections (
  recording_id  TEXT NOT NULL,
  frame_index   INTEGER NOT NULL,
  class_name    TEXT NOT NULL,
  confidence    REAL NOT NULL,
  x REAL NOT NULL,
  y REAL NOT NULL,
  w REAL NOT NULL,
  h REAL NOT NULL,
  FOREIGN KEY (recording_id, frame_index)
    REFERENCES detection_frames(recording_id, frame_index) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_det_recording ON detections(recording_id);

CREATE TABLE IF NOT EXISTS resource_samples (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  timestamp         TEXT NOT NULL,
  mode              TEXT NOT NULL,
  viewer_count      INTEGER NOT NULL,
  recording_count   INTEGER NOT NULL,
  cpu_percent       REAL,
  load_1m           REAL,
  load_5m           REAL,
  load_15m          REAL,
  memory_percent    REAL,
  process_memory_mb REAL,
  cpu_temp_c        REAL,
  disk_free_gb      REAL
);
CREATE INDEX IF NOT EXISTS idx_resource_samples_ts ON resource_samples(timestamp);
"""


_conn: sqlite3.Connection | None = None
# Writes are serialized; reads can ride the same lock since SQLite reads are
# fast and the recordings page is the only hot read path.
_lock = threading.Lock()


def init_db(db_path: Path) -> None:
    """Open the SQLite connection and ensure schema exists. Idempotent."""
    global _conn
    if _conn is not None:
        return
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    _conn = conn
    logger.info("SQLite index opened at %s", db_path)


def close_db() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def _require_conn() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("db not initialized; call init_db() first")
    return _conn


def _row_to_recording(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "filename": "video.mp4",
        "timestamp": row["timestamp"],
        "size": row["size"],
        "has_thumbnail": bool(row["has_thumbnail"]),
        "has_human": bool(row["has_human"]),
        "has_cat": bool(row["has_cat"]),
        "analyzed": bool(row["analyzed"]),
    }


def list_recordings(
    limit: int = 0,
    before: str | None = None,
    after: str | None = None,
    subject: str | None = None,
) -> list[dict]:
    """Return recordings newest-first.

    When ``limit > 0`` returns ``limit + 1`` rows so the API can compute
    ``has_more`` (matches the previous filesystem-cache behavior).
    """
    conn = _require_conn()
    clauses: list[str] = []
    params: list[object] = []
    if after:
        clauses.append("timestamp > ?")
        params.append(after)
    if before:
        clauses.append("timestamp < ?")
        params.append(before)
    if subject == "cat":
        clauses.append("has_cat = 1")
    elif subject == "human":
        clauses.append("has_human = 1")

    sql = "SELECT id, timestamp, size, has_thumbnail, analyzed, has_human, has_cat FROM recordings"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY timestamp DESC"
    if limit > 0:
        sql += " LIMIT ?"
        params.append(limit + 1)

    with _lock:
        cur = conn.execute(sql, params)
        return [_row_to_recording(r) for r in cur.fetchall()]


def insert_recording(
    recording_id: str,
    timestamp: str,
    size: int,
    has_thumbnail: bool,
) -> None:
    """Insert a newly-created recording. Safe to call multiple times (uses INSERT OR IGNORE)."""
    with _lock:
        _require_conn().execute(
            "INSERT OR IGNORE INTO recordings (id, timestamp, size, has_thumbnail) VALUES (?, ?, ?, ?)",
            (recording_id, timestamp, size, int(has_thumbnail)),
        )


def update_size(recording_id: str, size: int) -> None:
    """Refresh the on-disk size for a recording (used after analysis writes frames/)."""
    with _lock:
        _require_conn().execute(
            "UPDATE recordings SET size = ? WHERE id = ?",
            (size, recording_id),
        )


def update_analysis(
    recording_id: str,
    has_human: bool,
    has_cat: bool,
    analyzed_at: str,
    frames: Iterable[dict],
) -> None:
    """Persist the result of _analyze_recording in one transaction.

    ``frames`` is the same shape that previously went into detections.json:
    each item has ``frame_index``, ``timestamp_sec``, ``thumbnail`` and a
    ``detections`` list of {class, confidence, box: {x,y,w,h}} dicts.
    """
    conn = _require_conn()
    with _lock:
        conn.execute("BEGIN")
        try:
            conn.execute(
                "UPDATE recordings SET analyzed = 1, has_human = ?, has_cat = ?, analyzed_at = ? WHERE id = ?",
                (int(has_human), int(has_cat), analyzed_at, recording_id),
            )
            # Replace any prior frames/detections for this recording (idempotent re-analysis)
            conn.execute("DELETE FROM detection_frames WHERE recording_id = ?", (recording_id,))
            for frame in frames:
                conn.execute(
                    "INSERT INTO detection_frames (recording_id, frame_index, timestamp_sec, thumbnail) VALUES (?, ?, ?, ?)",
                    (
                        recording_id,
                        int(frame["frame_index"]),
                        float(frame["timestamp_sec"]),
                        str(frame["thumbnail"]),
                    ),
                )
                for det in frame.get("detections", []):
                    box = det.get("box", {})
                    conn.execute(
                        "INSERT INTO detections (recording_id, frame_index, class_name, confidence, x, y, w, h) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            recording_id,
                            int(frame["frame_index"]),
                            str(det["class"]),
                            float(det["confidence"]),
                            float(box.get("x", 0.0)),
                            float(box.get("y", 0.0)),
                            float(box.get("w", 0.0)),
                            float(box.get("h", 0.0)),
                        ),
                    )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def get_recording_detections(recording_id: str) -> dict | None:
    """Return the same payload that detections.json used to hold, or None if unanalyzed."""
    conn = _require_conn()
    with _lock:
        rec = conn.execute(
            "SELECT analyzed, has_human, has_cat, analyzed_at FROM recordings WHERE id = ?",
            (recording_id,),
        ).fetchone()
        if rec is None or not rec["analyzed"]:
            return None
        frame_rows = conn.execute(
            "SELECT frame_index, timestamp_sec, thumbnail FROM detection_frames "
            "WHERE recording_id = ? ORDER BY frame_index",
            (recording_id,),
        ).fetchall()
        det_rows = conn.execute(
            "SELECT frame_index, class_name, confidence, x, y, w, h FROM detections "
            "WHERE recording_id = ? ORDER BY frame_index",
            (recording_id,),
        ).fetchall()

    by_frame: dict[int, list[dict]] = {}
    for d in det_rows:
        by_frame.setdefault(d["frame_index"], []).append({
            "class": d["class_name"],
            "confidence": d["confidence"],
            "box": {"x": d["x"], "y": d["y"], "w": d["w"], "h": d["h"]},
        })

    frames = [
        {
            "frame_index": f["frame_index"],
            "timestamp_sec": f["timestamp_sec"],
            "thumbnail": f["thumbnail"],
            "detections": by_frame.get(f["frame_index"], []),
        }
        for f in frame_rows
    ]
    return {
        "has_human": bool(rec["has_human"]),
        "has_cat": bool(rec["has_cat"]),
        "analyzed_at": rec["analyzed_at"] or "",
        "frames": frames,
    }


def delete_recordings(ids: list[str]) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    with _lock:
        _require_conn().execute(
            f"DELETE FROM recordings WHERE id IN ({placeholders})",
            ids,
        )


def delete_recording(recording_id: str) -> None:
    with _lock:
        _require_conn().execute(
            "DELETE FROM recordings WHERE id = ?", (recording_id,)
        )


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


def _dir_size(rec_dir: Path) -> int:
    """Sum sizes of immediate files + one level of subdirs (matches old cache logic)."""
    total = 0
    for entry in rec_dir.iterdir():
        try:
            if entry.is_file():
                total += entry.stat().st_size
            elif entry.is_dir():
                total += sum(f.stat().st_size for f in entry.iterdir() if f.is_file())
        except FileNotFoundError:
            continue
    return total


def index_recording_dir(rec_dir: Path) -> bool:
    """Index a single on-disk recording directory into the DB.

    Returns True iff a detections.json was parsed (caller may then delete it).
    Safe to call repeatedly: uses INSERT OR REPLACE semantics through an
    explicit UPDATE for analysis data.
    """
    rec_id = rec_dir.name
    try:
        dt = datetime.strptime(rec_id, "%Y-%m-%d_%H-%M-%S")
        timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        timestamp = rec_id

    size = _dir_size(rec_dir)
    has_thumbnail = (rec_dir / "thumbnail.jpg").exists()

    insert_recording(rec_id, timestamp, size, has_thumbnail)
    update_size(rec_id, size)

    det_path = rec_dir / "detections.json"
    if not det_path.exists():
        return False

    try:
        data = json.loads(det_path.read_text())
    except Exception:
        logger.warning("Could not parse %s, skipping detection payload", det_path)
        return False

    update_analysis(
        rec_id,
        has_human=bool(data.get("has_human", False)),
        has_cat=bool(data.get("has_cat", False)),
        analyzed_at=str(data.get("analyzed_at", "")),
        frames=data.get("frames", []) or [],
    )
    return True
