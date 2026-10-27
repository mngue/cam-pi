"""Keep the archive inside its window and its disk budget.

Runs once per sync run after every camera has been visited. The age rule
does the real work: unsaved clips older than max_age_days go. The size
rules are a backstop for the OS SSD: while total size exceeds max_bytes or
free space is below min_free_bytes, the oldest unsaved clips go, across
all cameras. Saved clips are never pruned.

A prune writes the tombstone first and deletes the directory second, so a
kill in between leaves a directory the next run's reconcile removes,
rather than a row pointing at nothing.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex
from catcam.recordings.storage import safe_recording_dir

logger = logging.getLogger(__name__)


def _delete_clip(config: ArchiveConfig, row: dict[str, Any]) -> None:
    camera_dir = config.clips_dir / row["camera_id"]
    clip_dir = safe_recording_dir(camera_dir, row["id"])
    if clip_dir is not None and clip_dir.is_dir():
        shutil.rmtree(clip_dir)


def enforce(
    index: ArchiveIndex,
    config: ArchiveConfig,
    *,
    now: datetime,
    disk_free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    dry_run: bool = False,
) -> int:
    """Prune what the rules say to. Returns bytes freed (or would free)."""
    freed = 0
    at = now.isoformat(timespec="seconds")
    # In a dry run nothing leaves the index, so the size pass must not count
    # a clip the age pass already claimed.
    claimed: set[tuple[str, str]] = set()

    window_ts = int((now - timedelta(days=config.max_age_days)).timestamp())
    for row in index.unsaved_older_than(window_ts):
        logger.info("retention: %s/%s is older than %d days", row["camera_id"], row["id"], config.max_age_days)
        freed += row["size"]
        if dry_run:
            claimed.add((row["camera_id"], row["id"]))
            continue
        index.prune(row["camera_id"], row["id"], reason="age", at=at)
        _delete_clip(config, row)

    def over_budget() -> str | None:
        total = index.total_bytes() - (freed if dry_run else 0)
        if total > config.max_bytes:
            return f"archive is {total // 1_048_576} MB, cap is {config.max_bytes // 1_048_576} MB"
        if config.clips_dir.exists():
            free = disk_free(config.clips_dir)
            if free < config.min_free_bytes:
                return f"{free // 1_048_576} MB free, floor is {config.min_free_bytes // 1_048_576} MB"
        return None

    while (reason := over_budget()) is not None:
        # The window grows with what a dry run has claimed, so a long dry run
        # over a very full archive can't run out of fresh candidates early.
        candidates = [
            r for r in index.oldest_unsaved(limit=50 + len(claimed))
            if (r["camera_id"], r["id"]) not in claimed
        ]
        if not candidates:
            logger.warning("retention: %s, but only saved clips remain; nothing left to prune", reason)
            break
        row = candidates[0]
        logger.warning("retention: %s, pruning %s/%s", reason, row["camera_id"], row["id"])
        freed += row["size"]
        if dry_run:
            claimed.add((row["camera_id"], row["id"]))
            continue
        index.prune(row["camera_id"], row["id"], reason="size", at=at)
        _delete_clip(config, row)

    return freed
