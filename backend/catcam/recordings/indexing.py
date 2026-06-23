from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from catcam.recordings.repository import insert_recording, update_analysis, update_size

logger = logging.getLogger(__name__)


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
