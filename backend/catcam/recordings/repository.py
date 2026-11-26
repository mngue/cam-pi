"""SQLite index of recordings + detection metadata.

The DB lives next to the recordings directory and is the authoritative source
for the recordings list. Videos, thumbnails, and detection frame JPEGs stay on
disk; only metadata is stored here.

Per-Pi: each Pi runs its own backend with its own recordings.db. Since phase
4 it is also the upload queue: a recording is waiting for jupiter while
uploaded_at is NULL (catcam/upload/).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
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
  analyzed_at   TEXT,
  saved         INTEGER NOT NULL DEFAULT 0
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


# Run after _SCHEMA. Kept out of it because a pre-saved DB has no `saved`
# column until _migrate() adds one, and an index on it would fail first.
_SAVED_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_rec_saved_ts ON recordings(timestamp DESC) WHERE saved = 1"
)
_PENDING_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_rec_pending ON recordings(timestamp) WHERE uploaded_at IS NULL"
)

#: upload_result values that mean jupiter has the clip or never wants it, so
#: delete_after_upload may remove the Pi's copy. "rejected" is not one:
#: jupiter refused that clip as broken, so it is kept for retention_days (or
#: until the disk is low) for a person to look at, never deleted early.
DONE_UPLOAD_RESULTS = ("stored", "have", "declined")
FINISHED_UPLOAD_RESULTS = DONE_UPLOAD_RESULTS + ("rejected",)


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
    _migrate(conn)
    _conn = conn
    logger.info("SQLite index opened at %s", db_path)


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring a recordings table created by an older version up to date."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(recordings)")}
    if "saved" not in columns:
        conn.execute("ALTER TABLE recordings ADD COLUMN saved INTEGER NOT NULL DEFAULT 0")
        logger.info("Added recordings.saved column")
    conn.execute(_SAVED_INDEX)
    if "uploaded_at" not in columns:
        conn.execute("ALTER TABLE recordings ADD COLUMN uploaded_at TEXT")
        conn.execute("ALTER TABLE recordings ADD COLUMN upload_result TEXT")
        logger.info("Added recordings.uploaded_at and upload_result columns")
    conn.execute(_PENDING_INDEX)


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
        "saved": bool(row["saved"]),
    }


def list_recordings(
    limit: int = 0,
    before: str | None = None,
    after: str | None = None,
    subject: str | None = None,
    saved: bool | None = None,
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
    if saved is not None:
        clauses.append("saved = 1" if saved else "saved = 0")

    sql = (
        "SELECT id, timestamp, size, has_thumbnail, analyzed, has_human, has_cat, saved "
        "FROM recordings"
    )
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


def set_has_thumbnail(recording_id: str, has_thumbnail: bool) -> None:
    """Update the thumbnail flag (used when analysis promotes a better frame)."""
    with _lock:
        _require_conn().execute(
            "UPDATE recordings SET has_thumbnail = ? WHERE id = ?",
            (int(has_thumbnail), recording_id),
        )


def set_saved(recording_id: str, saved: bool) -> bool:
    """Flag or unflag a recording. Saved recordings are never deleted.

    Returns False when no such recording is indexed.
    """
    with _lock:
        cur = _require_conn().execute(
            "UPDATE recordings SET saved = ? WHERE id = ?",
            (int(saved), recording_id),
        )
        return cur.rowcount > 0


def get_recording(recording_id: str) -> dict | None:
    conn = _require_conn()
    with _lock:
        row = conn.execute(
            "SELECT id, timestamp, size, has_thumbnail, analyzed, has_human, has_cat, saved "
            "FROM recordings WHERE id = ?",
            (recording_id,),
        ).fetchone()
    return _row_to_recording(row) if row else None


def saved_ids() -> set[str]:
    """IDs of every saved recording."""
    conn = _require_conn()
    with _lock:
        rows = conn.execute("SELECT id FROM recordings WHERE saved = 1").fetchall()
    return {r["id"] for r in rows}


def count_recordings() -> int:
    """Number of indexed recordings, counted in SQL rather than by loading every row."""
    conn = _require_conn()
    with _lock:
        row = conn.execute("SELECT COUNT(*) FROM recordings").fetchone()
    return int(row[0])


def update_analysis(
    recording_id: str,
    has_human: bool,
    has_cat: bool,
    analyzed_at: str,
    frames: Iterable[dict],
) -> None:
    """Persist the result of RecordingAnalyzer.analyze in one transaction.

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


# -- the upload queue (phase 4) -------------------------------------------------


def pending_uploads(limit: int) -> list[dict]:
    """Recordings not yet handled by jupiter, newest first."""
    with _lock:
        rows = _require_conn().execute(
            "SELECT id, timestamp, size, has_thumbnail, analyzed, has_human, has_cat, saved "
            "FROM recordings WHERE uploaded_at IS NULL ORDER BY timestamp DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [_row_to_recording(r) for r in rows]


def pending_upload_count() -> int:
    with _lock:
        row = _require_conn().execute(
            "SELECT COUNT(*) FROM recordings WHERE uploaded_at IS NULL"
        ).fetchone()
    return int(row[0])


def mark_uploaded(recording_id: str, result: str, at: str) -> None:
    """Take a recording off the queue: stored, have, declined or rejected."""
    with _lock:
        _require_conn().execute(
            "UPDATE recordings SET uploaded_at = ?, upload_result = ? WHERE id = ?",
            (at, result, recording_id),
        )


def _ids_with_result(results: tuple[str, ...]) -> set[str]:
    marks = ",".join("?" * len(results))
    with _lock:
        rows = _require_conn().execute(
            f"SELECT id FROM recordings WHERE upload_result IN ({marks})", results
        ).fetchall()
    return {r["id"] for r in rows}


def uploaded_ids() -> set[str]:
    """Recordings jupiter has (or never wants): delete_after_upload may remove them."""
    return _ids_with_result(DONE_UPLOAD_RESULTS)


def finished_upload_ids() -> set[str]:
    """Recordings the queue is done with, rejected ones included: age and
    low disk may remove them like any clip on a Pi that doesn't push."""
    return _ids_with_result(FINISHED_UPLOAD_RESULTS)


def rejected_upload_count() -> int:
    with _lock:
        row = _require_conn().execute(
            "SELECT COUNT(*) FROM recordings WHERE upload_result = 'rejected'"
        ).fetchone()
    return int(row[0])


def upload_marks() -> dict[str, tuple[str, str]]:
    """{id: (uploaded_at, upload_result)} for every finished recording, so a
    rebuild of the index can carry the queue state across."""
    with _lock:
        rows = _require_conn().execute(
            "SELECT id, uploaded_at, upload_result FROM recordings WHERE uploaded_at IS NOT NULL"
        ).fetchall()
    return {r["id"]: (r["uploaded_at"], r["upload_result"]) for r in rows}
