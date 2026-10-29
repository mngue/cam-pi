"""The archive index: one SQLite file over every camera's clips on jupiter.

Shaped for phase 2, which serves the UI from it, rather than just for sync
bookkeeping: rows are keyed by (camera_id, id), ordered by an epoch ts, and
paged by keyset on (ts, camera_id, id) so two cameras recording in the same
second never lose a clip between pages.

Every index column is ascending. SQLite walks an ascending index backwards
for a DESC query; a ts DESC index with an ascending tiebreak forced a temp
B-tree sort in testing (27 ms vs 0.03 ms per page at 500k rows).

Unlike catcam.recordings.repository this is a class, not module globals: the
maintain, analyze, the CLI and the web app each open their own connection.
"""

from __future__ import annotations

import base64
import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 3

_SCHEMA_V1 = """
CREATE TABLE recordings (
  camera_id     TEXT NOT NULL,
  id            TEXT NOT NULL,
  ts            INTEGER NOT NULL,
  timestamp     TEXT NOT NULL,
  size          INTEGER NOT NULL,
  analyzed      INTEGER NOT NULL,
  has_cat       INTEGER NOT NULL,
  has_human     INTEGER NOT NULL,
  saved         INTEGER NOT NULL,
  archived_at   TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  PRIMARY KEY (camera_id, id)
);
CREATE INDEX rec_ts      ON recordings(ts, camera_id, id);
CREATE INDEX rec_cam_ts  ON recordings(camera_id, ts, id);
CREATE INDEX rec_cat_ts  ON recordings(ts, camera_id, id) WHERE has_cat = 1;
CREATE INDEX rec_cam_cat ON recordings(camera_id, ts, id) WHERE has_cat = 1;
CREATE INDEX rec_saved   ON recordings(ts, camera_id, id) WHERE saved = 1;

CREATE TABLE pruned (
  camera_id  TEXT NOT NULL,
  id         TEXT NOT NULL,
  ts         INTEGER NOT NULL,
  reason     TEXT NOT NULL,
  pruned_at  TEXT NOT NULL,
  PRIMARY KEY (camera_id, id)
);

CREATE TABLE sync_state (
  camera_id             TEXT PRIMARY KEY,
  last_success_at       TEXT,
  last_error            TEXT,
  last_error_at         TEXT,
  failing_since         TEXT,
  consecutive_failures  INTEGER NOT NULL DEFAULT 0,
  last_alert_at         TEXT
);
"""

#: Schema v2 (phase 2): a saved flag the server set wins over the Pi's listing.
_SCHEMA_V2 = """
ALTER TABLE recordings ADD COLUMN saved_by_server INTEGER NOT NULL DEFAULT 0;
"""

#: Schema v3 (phase 3): detections live here, not only in detections.json,
#: and a row records which detector produced them.
_SCHEMA_V3 = """
ALTER TABLE recordings ADD COLUMN analyzed_at TEXT;
ALTER TABLE recordings ADD COLUMN analyzed_by TEXT;

CREATE TABLE detection_frames (
  camera_id      TEXT NOT NULL,
  id             TEXT NOT NULL,
  frame_index    INTEGER NOT NULL,
  timestamp_sec  REAL NOT NULL,
  thumbnail      TEXT NOT NULL,
  PRIMARY KEY (camera_id, id, frame_index)
);
CREATE TABLE detections (
  camera_id    TEXT NOT NULL,
  id           TEXT NOT NULL,
  frame_index  INTEGER NOT NULL,
  class_name   TEXT NOT NULL,
  confidence   REAL NOT NULL,
  x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
  FOREIGN KEY (camera_id, id, frame_index)
    REFERENCES detection_frames(camera_id, id, frame_index) ON DELETE CASCADE
);
CREATE INDEX det_clip  ON detections(camera_id, id);
CREATE INDEX det_class ON detections(class_name, camera_id, id);
"""

_ROW_COLUMNS = (
    "camera_id, id, ts, timestamp, size, analyzed, has_cat, has_human, saved, archived_at, "
    "last_seen_at, saved_by_server, analyzed_at, analyzed_by"
)


def epoch(timestamp: str) -> int:
    """UTC epoch seconds for an offset-aware ISO timestamp from a node.

    A naive value (an old node, or a hand-written meta.json) is taken as
    local time, matching how the node itself interprets it.
    """
    return int(datetime.fromisoformat(timestamp).timestamp())


def encode_cursor(ts: int, camera_id: str, rid: str) -> str:
    raw = json.dumps([ts, camera_id, rid], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[int, str, str]:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        ts, camera_id, rid = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, TypeError) as exc:
        raise ValueError("bad cursor") from exc
    if not isinstance(ts, int) or not isinstance(camera_id, str) or not isinstance(rid, str):
        raise ValueError("bad cursor")
    return ts, camera_id, rid


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "camera_id": row["camera_id"],
        "id": row["id"],
        "ts": row["ts"],
        "timestamp": row["timestamp"],
        "size": row["size"],
        "analyzed": bool(row["analyzed"]),
        "has_cat": bool(row["has_cat"]),
        "has_human": bool(row["has_human"]),
        "saved": bool(row["saved"]),
        "archived_at": row["archived_at"],
        "last_seen_at": row["last_seen_at"],
        "saved_by_server": bool(row["saved_by_server"]),
        "analyzed_at": row["analyzed_at"],
        "analyzed_by": row["analyzed_by"],
    }


class ArchiveIndex:
    def __init__(self, db_path: Path):
        in_memory = str(db_path) == ":memory:"
        if not in_memory:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        if not in_memory:
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        # Per connection, never only in the migration: SQLite's default is
        # off, and without it ON DELETE CASCADE from detection_frames to
        # detections is a comment, not behaviour.
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> ArchiveIndex:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        # executescript() commits any open transaction first, so each step
        # carries its own BEGIN/COMMIT and bumps user_version inside it: a
        # crash mid-step leaves the version unchanged and the step reruns.
        if version < 1:
            # A fresh database gets every step at once.
            self.conn.executescript(
                f"BEGIN;{_SCHEMA_V1}{_SCHEMA_V2}{_SCHEMA_V3}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;"
            )
        else:
            if version < 2:
                self.conn.executescript(f"BEGIN;{_SCHEMA_V2}PRAGMA user_version = 2;COMMIT;")
            if version < 3:
                self.conn.executescript(f"BEGIN;{_SCHEMA_V3}PRAGMA user_version = 3;COMMIT;")
        logger.info("archive.db schema at version %d", SCHEMA_VERSION)

    # -- recordings -------------------------------------------------------

    def get(self, camera_id: str, rid: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {_ROW_COLUMNS} FROM recordings WHERE camera_id = ? AND id = ?",
            (camera_id, rid),
        ).fetchone()
        return _row_to_dict(row) if row else None

    def upsert(self, row: dict[str, Any]) -> None:
        """Insert or replace a clip's row, and clear any tombstone for it."""
        self.conn.execute("BEGIN")
        try:
            # A re-upsert (analysis refresh, reconcile) must not drop a flag
            # the server set: a server-saved row keeps its saved value.
            existing = self.conn.execute(
                "SELECT saved, saved_by_server, has_cat, has_human, analyzed_at, analyzed_by "
                "FROM recordings WHERE camera_id = ? AND id = ?",
                (row["camera_id"], row["id"]),
            ).fetchone()
            saved = int(bool(row["saved"]))
            by_server = int(bool(row.get("saved_by_server", False)))
            if existing is not None and existing["saved_by_server"]:
                saved, by_server = existing["saved"], 1
            # Likewise an analysis jupiter did survives a re-upsert from the
            # node's listing (which never knows about it).
            analyzed = int(bool(row["analyzed"]))
            has_cat, has_human = int(bool(row["has_cat"])), int(bool(row["has_human"]))
            analyzed_at, analyzed_by = row.get("analyzed_at"), row.get("analyzed_by")
            if existing is not None and existing["analyzed_by"] == "jupiter":
                analyzed, has_cat, has_human = 1, existing["has_cat"], existing["has_human"]
                analyzed_at, analyzed_by = existing["analyzed_at"], "jupiter"
            self.conn.execute(
                f"INSERT OR REPLACE INTO recordings ({_ROW_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["camera_id"],
                    row["id"],
                    int(row["ts"]),
                    row["timestamp"],
                    int(row["size"]),
                    analyzed,
                    has_cat,
                    has_human,
                    saved,
                    row["archived_at"],
                    row["last_seen_at"],
                    by_server,
                    analyzed_at,
                    analyzed_by,
                ),
            )
            self.conn.execute(
                "DELETE FROM pruned WHERE camera_id = ? AND id = ?",
                (row["camera_id"], row["id"]),
            )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def insert_unless_pruned(self, row: dict[str, Any]) -> bool:
        """Index a newly arrived clip unless it is tombstoned or already
        indexed. True if it inserted.

        One statement, so a delete that lands while a clip is being written
        can't be undone by the write: either the tombstone exists when this
        runs and nothing is inserted, or the row is inserted first and the
        delete then removes it. Unlike upsert it never clears a tombstone.
        """
        cur = self.conn.execute(
            f"INSERT INTO recordings ({_ROW_COLUMNS}) "
            "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ? "
            "WHERE NOT EXISTS (SELECT 1 FROM pruned WHERE camera_id = ? AND id = ?) "
            "ON CONFLICT (camera_id, id) DO NOTHING",
            (
                row["camera_id"],
                row["id"],
                int(row["ts"]),
                row["timestamp"],
                int(row["size"]),
                int(bool(row["analyzed"])),
                int(bool(row["has_cat"])),
                int(bool(row["has_human"])),
                int(bool(row["saved"])),
                row["archived_at"],
                row["last_seen_at"],
                int(bool(row.get("saved_by_server", False))),
                row.get("analyzed_at"),
                row.get("analyzed_by"),
                row["camera_id"],
                row["id"],
            ),
        )
        return cur.rowcount == 1

    def update_flags(self, camera_id: str, rid: str, *, saved: bool, last_seen_at: str) -> None:
        """Mirror what the node still says about a clip we hold. Only the
        saved flag, and only while the server hasn't set it: once a user
        saves through jupiter, jupiter owns the decision. analyzed/has_cat/
        has_human describe what the directory holds and are set by the
        upsert that stores the detections."""
        self.conn.execute(
            "UPDATE recordings SET saved = CASE WHEN saved_by_server THEN saved ELSE ? END, "
            "last_seen_at = ? WHERE camera_id = ? AND id = ?",
            (int(saved), last_seen_at, camera_id, rid),
        )

    def set_saved(self, camera_id: str, rid: str, saved: bool) -> dict[str, Any] | None:
        """A user saved or unsaved a clip through the server. From now on the
        Pi's listing no longer overrides it. Returns the row, or None."""
        cur = self.conn.execute(
            "UPDATE recordings SET saved = ?, saved_by_server = 1 WHERE camera_id = ? AND id = ?",
            (int(saved), camera_id, rid),
        )
        if cur.rowcount == 0:
            return None
        return self.get(camera_id, rid)

    def update_size(self, camera_id: str, rid: str, size: int) -> None:
        self.conn.execute(
            "UPDATE recordings SET size = ? WHERE camera_id = ? AND id = ?",
            (int(size), camera_id, rid),
        )

    def ids(self, camera_id: str) -> set[str]:
        rows = self.conn.execute("SELECT id FROM recordings WHERE camera_id = ?", (camera_id,))
        return {r["id"] for r in rows}

    def unanalyzed(self, camera_id: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Clips with no analysis yet, oldest first so a backlog drains in order."""
        sql = f"SELECT {_ROW_COLUMNS} FROM recordings WHERE analyzed = 0"
        params: list[Any] = []
        if camera_id is not None:
            sql += " AND camera_id = ?"
            params.append(camera_id)
        sql += " ORDER BY ts, camera_id, id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [_row_to_dict(r) for r in self.conn.execute(sql, params)]

    def pending_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM recordings WHERE analyzed = 0").fetchone()[0])

    def analyzed_since(self, at: str, *, by: str = "jupiter") -> int:
        return int(
            self.conn.execute(
                "SELECT COUNT(*) FROM recordings WHERE analyzed_by = ? AND analyzed_at >= ?", (by, at)
            ).fetchone()[0]
        )

    # -- detections -------------------------------------------------------

    def record_analysis(
        self,
        camera_id: str,
        rid: str,
        *,
        has_cat: bool,
        has_human: bool,
        analyzed_at: str,
        analyzed_by: str,
        frames: list[dict[str, Any]],
    ) -> bool:
        """Store a clip's detections and mark it analyzed, in one transaction.

        `frames` has the shape detections.json uses: each item carries
        frame_index, timestamp_sec, thumbnail and a detections list of
        {class, confidence, box: {x, y, w, h}}. Replaces any prior analysis
        for the clip. False if the clip isn't indexed.
        """
        self.conn.execute("BEGIN")
        try:
            cur = self.conn.execute(
                "UPDATE recordings SET analyzed = 1, has_cat = ?, has_human = ?, analyzed_at = ?, "
                "analyzed_by = ? WHERE camera_id = ? AND id = ?",
                (int(has_cat), int(has_human), analyzed_at, analyzed_by, camera_id, rid),
            )
            if cur.rowcount == 0:
                self.conn.execute("ROLLBACK")
                return False
            # Explicit, not via the cascade: a connection that somehow lacks
            # the pragma must still never double up a clip's detections.
            self.conn.execute("DELETE FROM detections WHERE camera_id = ? AND id = ?", (camera_id, rid))
            self.conn.execute(
                "DELETE FROM detection_frames WHERE camera_id = ? AND id = ?", (camera_id, rid)
            )
            for frame in frames:
                self.conn.execute(
                    "INSERT INTO detection_frames (camera_id, id, frame_index, timestamp_sec, thumbnail) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (camera_id, rid, int(frame["frame_index"]), float(frame["timestamp_sec"]), str(frame["thumbnail"])),
                )
                for det in frame.get("detections", []):
                    box = det.get("box", {})
                    self.conn.execute(
                        "INSERT INTO detections (camera_id, id, frame_index, class_name, confidence, x, y, w, h) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            camera_id, rid, int(frame["frame_index"]), str(det["class"]), float(det["confidence"]),
                            float(box.get("x", 0.0)), float(box.get("y", 0.0)),
                            float(box.get("w", 0.0)), float(box.get("h", 0.0)),
                        ),
                    )
            self.conn.execute("COMMIT")
            return True
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def has_detection_rows(self, camera_id: str, rid: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM detection_frames WHERE camera_id = ? AND id = ? LIMIT 1", (camera_id, rid)
        ).fetchone()
        return row is not None

    def get_detections(self, camera_id: str, rid: str) -> dict[str, Any] | None:
        """The node's /detections payload, from the tables. None if unanalyzed."""
        rec = self.conn.execute(
            "SELECT analyzed, has_cat, has_human, analyzed_at FROM recordings WHERE camera_id = ? AND id = ?",
            (camera_id, rid),
        ).fetchone()
        if rec is None or not rec["analyzed"]:
            return None
        frame_rows = self.conn.execute(
            "SELECT frame_index, timestamp_sec, thumbnail FROM detection_frames "
            "WHERE camera_id = ? AND id = ? ORDER BY frame_index",
            (camera_id, rid),
        ).fetchall()
        det_rows = self.conn.execute(
            "SELECT frame_index, class_name, confidence, x, y, w, h FROM detections "
            "WHERE camera_id = ? AND id = ? ORDER BY frame_index",
            (camera_id, rid),
        ).fetchall()
        by_frame: dict[int, list[dict[str, Any]]] = {}
        for d in det_rows:
            by_frame.setdefault(d["frame_index"], []).append(
                {
                    "class": d["class_name"],
                    "confidence": d["confidence"],
                    "box": {"x": d["x"], "y": d["y"], "w": d["w"], "h": d["h"]},
                }
            )
        return {
            "has_human": bool(rec["has_human"]),
            "has_cat": bool(rec["has_cat"]),
            "analyzed_at": rec["analyzed_at"] or "",
            "frames": [
                {
                    "frame_index": f["frame_index"],
                    "timestamp_sec": f["timestamp_sec"],
                    "thumbnail": f["thumbnail"],
                    "detections": by_frame.get(f["frame_index"], []),
                }
                for f in frame_rows
            ],
        }

    def last_cat_at(self, camera_id: str) -> int | None:
        """Epoch of the newest clip on this camera with a cat, for the
        notification cooldown."""
        row = self.conn.execute(
            "SELECT MAX(ts) FROM recordings WHERE camera_id = ? AND has_cat = 1", (camera_id,)
        ).fetchone()
        return int(row[0]) if row and row[0] is not None else None

    def oldest_unsaved(self, limit: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"SELECT {_ROW_COLUMNS} FROM recordings WHERE saved = 0 "
            "ORDER BY ts, camera_id, id LIMIT ?",
            (limit,),
        )
        return [_row_to_dict(r) for r in rows]

    def unsaved_older_than(self, ts: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"SELECT {_ROW_COLUMNS} FROM recordings WHERE saved = 0 AND ts < ? "
            "ORDER BY ts, camera_id, id",
            (ts,),
        )
        return [_row_to_dict(r) for r in rows]

    def total_bytes(self) -> int:
        return int(self.conn.execute("SELECT COALESCE(SUM(size), 0) FROM recordings").fetchone()[0])

    # -- tombstones -------------------------------------------------------

    def is_pruned(self, camera_id: str, rid: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM pruned WHERE camera_id = ? AND id = ?", (camera_id, rid)
        ).fetchone()
        return row is not None

    def pruned_ids(self, camera_id: str) -> set[str]:
        rows = self.conn.execute("SELECT id FROM pruned WHERE camera_id = ?", (camera_id,))
        return {r["id"] for r in rows}

    def prune(self, camera_id: str, rid: str, *, reason: str, at: str) -> bool:
        """Move a clip's row to the tombstones. False if there was no row."""
        self.conn.execute("BEGIN")
        try:
            row = self.conn.execute(
                "SELECT ts FROM recordings WHERE camera_id = ? AND id = ?", (camera_id, rid)
            ).fetchone()
            if row is None:
                self.conn.execute("ROLLBACK")
                return False
            self.conn.execute(
                "INSERT OR REPLACE INTO pruned (camera_id, id, ts, reason, pruned_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (camera_id, rid, row["ts"], reason, at),
            )
            self.conn.execute("DELETE FROM detections WHERE camera_id = ? AND id = ?", (camera_id, rid))
            self.conn.execute(
                "DELETE FROM detection_frames WHERE camera_id = ? AND id = ?", (camera_id, rid)
            )
            self.conn.execute(
                "DELETE FROM recordings WHERE camera_id = ? AND id = ?", (camera_id, rid)
            )
            self.conn.execute("COMMIT")
            return True
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    # -- paging -----------------------------------------------------------

    def page(
        self,
        *,
        cursor: str | None = None,
        before_ts: int | None = None,
        after_ts: int | None = None,
        camera_id: str | None = None,
        subject: str | None = None,
        saved: bool | None = None,
        limit: int = 20,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page newest first, and the cursor for the next page or None.

        Keyset on (ts, camera_id, id): every row is visited exactly once even
        when rows are added or pruned between pages. before_ts serves the
        frontend's before=<timestamp> paging and is strict, like the node's
        filter: the bound row itself is excluded.
        """
        clauses: list[str] = []
        params: list[Any] = []
        if cursor:
            ts, cam, rid = decode_cursor(cursor)
            clauses.append("(ts, camera_id, id) < (?, ?, ?)")
            params.extend([ts, cam, rid])
        if before_ts is not None:
            clauses.append("ts < ?")
            params.append(int(before_ts))
        if after_ts is not None:
            # The node's after= is strict too (timestamp > after).
            clauses.append("ts > ?")
            params.append(int(after_ts))
        if camera_id is not None:
            clauses.append("camera_id = ?")
            params.append(camera_id)
        if subject == "cat":
            clauses.append("has_cat = 1")
        elif subject == "human":
            clauses.append("has_human = 1")
        if saved is not None:
            clauses.append("saved = 1" if saved else "saved = 0")
        sql = f"SELECT {_ROW_COLUMNS} FROM recordings"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY ts DESC, camera_id DESC, id DESC LIMIT ?"
        params.append(limit + 1)
        rows = [_row_to_dict(r) for r in self.conn.execute(sql, params)]
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = encode_cursor(last["ts"], last["camera_id"], last["id"])
        return rows, next_cursor

    def page_plan(self, **kwargs: Any) -> list[str]:
        """EXPLAIN QUERY PLAN for a page() shape; tests check for no temp B-tree."""
        clauses: list[str] = []
        params: list[Any] = []
        if kwargs.get("cursor"):
            clauses.append("(ts, camera_id, id) < (?, ?, ?)")
            params.extend([0, "", ""])
        if kwargs.get("before_ts") is not None:
            clauses.append("ts < ?")
            params.append(0)
        if kwargs.get("camera_id") is not None:
            clauses.append("camera_id = ?")
            params.append(kwargs["camera_id"])
        if kwargs.get("subject") == "cat":
            clauses.append("has_cat = 1")
        if kwargs.get("saved") is not None:
            clauses.append("saved = 1" if kwargs["saved"] else "saved = 0")
        sql = f"SELECT {_ROW_COLUMNS} FROM recordings"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY ts DESC, camera_id DESC, id DESC LIMIT 21"
        return [r[3] for r in self.conn.execute("EXPLAIN QUERY PLAN " + sql, params)]

    # -- sync state -------------------------------------------------------

    def record_success(self, camera_id: str, at: str) -> None:
        self.conn.execute(
            "INSERT INTO sync_state (camera_id, last_success_at, consecutive_failures) "
            "VALUES (?, ?, 0) "
            "ON CONFLICT(camera_id) DO UPDATE SET last_success_at = excluded.last_success_at, "
            "last_error = NULL, last_error_at = NULL, failing_since = NULL, "
            "consecutive_failures = 0",
            (camera_id, at),
        )

    def record_failure(self, camera_id: str, error: str, at: str) -> None:
        # failing_since is set by the first failure of a streak and kept by
        # the rest, so an alert can measure how long the camera has been down.
        self.conn.execute(
            "INSERT INTO sync_state (camera_id, last_error, last_error_at, failing_since, "
            "consecutive_failures) VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT(camera_id) DO UPDATE SET last_error = excluded.last_error, "
            "last_error_at = excluded.last_error_at, "
            "failing_since = COALESCE(failing_since, excluded.failing_since), "
            "consecutive_failures = consecutive_failures + 1",
            (camera_id, error, at, at),
        )

    def sync_state(self, camera_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM sync_state WHERE camera_id = ?", (camera_id,)
        ).fetchone()
        return dict(row) if row else None

    def due_alerts(
        self, now: datetime, after_hours: int, *, camera_ids: set[str] | None = None
    ) -> list[dict[str, Any]]:
        """Cameras whose current failure streak is at least after_hours old
        and that weren't alerted in the last 24 hours. Restricted to
        camera_ids when given, so a camera removed from the config stops
        alerting."""
        due: list[dict[str, Any]] = []
        for row in self.conn.execute("SELECT * FROM sync_state WHERE failing_since IS NOT NULL"):
            state = dict(row)
            if camera_ids is not None and state["camera_id"] not in camera_ids:
                continue
            failing_for = (now - datetime.fromisoformat(state["failing_since"])).total_seconds() / 3600
            if failing_for < after_hours:
                continue
            last_alert = state["last_alert_at"]
            if last_alert and (now - datetime.fromisoformat(last_alert)).total_seconds() < 86400:
                continue
            due.append(state)
        return due

    def mark_alerted(self, camera_id: str, at: str) -> None:
        self.conn.execute(
            "UPDATE sync_state SET last_alert_at = ? WHERE camera_id = ?", (at, camera_id)
        )

    # -- reporting --------------------------------------------------------

    def stats(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT r.camera_id, COUNT(*) AS count, SUM(r.size) AS bytes, "
            "MIN(r.timestamp) AS oldest, MAX(r.timestamp) AS newest, "
            "SUM(r.saved) AS saved, s.last_success_at, s.last_error "
            "FROM recordings r LEFT JOIN sync_state s ON s.camera_id = r.camera_id "
            "GROUP BY r.camera_id ORDER BY r.camera_id"
        )
        result = [dict(r) for r in rows]
        seen = {r["camera_id"] for r in result}
        for row in self.conn.execute("SELECT * FROM sync_state ORDER BY camera_id"):
            if row["camera_id"] not in seen:
                result.append(
                    {
                        "camera_id": row["camera_id"],
                        "count": 0,
                        "bytes": 0,
                        "oldest": None,
                        "newest": None,
                        "saved": 0,
                        "last_success_at": row["last_success_at"],
                        "last_error": row["last_error"],
                    }
                )
        return result
