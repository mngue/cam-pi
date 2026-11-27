"""How a clip is laid out on jupiter's disk, shared by ingest, reconcile,
analysis and the server's routes.

    clips/<camera_id>/<id>/video.mp4
                          thumbnail_sm.jpg   (optional)
                          meta.json          (written last: marks it complete)
                          frames/NNNNN.jpg   (jupiter's analysis)

A clip is built aside, in <id>.incoming/, and renamed into place when
complete, then indexed, so a reader never sees a half-written clip.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from catcam.archive.index import epoch

META_NAME = "meta.json"
THUMBNAIL_NAME = "thumbnail_sm.jpg"
VIDEO_NAME = "video.mp4"
DETECTIONS_NAME = "detections.json"
#: Half-copied clips from the pull, before phase 4. Reconcile still removes them.
TMP_SUFFIX = ".tmp"
#: A push being staged.
INCOMING_SUFFIX = ".incoming"
#: Staging untouched this long belongs to an upload that died. Used by both
#: the server's startup sweep and maintain's reconcile.
STALE_INCOMING_SECONDS = 3600

#: Frame files are named by the analyzer as a five-digit frame index. Anything
#: else is refused before it becomes a path.
FRAME_NAME = re.compile(r"^\d{5}\.jpg$")


def is_valid_id(rid: str) -> bool:
    """Recording ids are YYYY-MM-DD_HH-MM-SS; anything else is refused before
    it becomes a path component."""
    if len(rid) != 19 or rid[10] != "_":
        return False
    try:
        datetime.strptime(rid, "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return False
    return True


def atomic_write_json(path: Path, payload: Any) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(payload, indent=2, sort_keys=True))
    os.replace(part, path)


def meta(camera_id: str, row: dict[str, Any], archived_at: str) -> dict[str, Any]:
    return {**row, "camera_id": camera_id, "archived_at": archived_at}


def index_row(camera_id: str, row: dict[str, Any], *, size: int, archived_at: str, seen_at: str) -> dict[str, Any]:
    return {
        "camera_id": camera_id,
        "id": row["id"],
        "ts": epoch(row["timestamp"]),
        "timestamp": row["timestamp"],
        "size": size,
        "analyzed": bool(row.get("analyzed")),
        "has_cat": bool(row.get("has_cat")),
        "has_human": bool(row.get("has_human")),
        "saved": bool(row.get("saved")),
        "archived_at": archived_at,
        "last_seen_at": seen_at,
        # Present in a meta.json jupiter's analyzer wrote. Reconcile must
        # not lose who analyzed a clip.
        "analyzed_at": row.get("analyzed_at"),
        "analyzed_by": row.get("analyzed_by"),
    }
