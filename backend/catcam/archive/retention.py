"""Keep the archive inside its window and its disk budget.

Runs once per maintain run after every camera has been visited. The age rule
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

    # Free space is read once and modelled from there: a dry run never frees
    # anything, and in a real run a prune that frees less than the clip's
    # recorded size (or nothing, because the directory was already gone)
    # must not turn into a loop that empties the archive. The size cap is a
    # backstop for the OS disk, not a licence to prune everything when the
    # disk is full for some other reason (Plex, logs): once the clips can't
    # fix it, stop and say so.
    free_now = disk_free(config.clips_dir) if config.clips_dir.exists() else config.min_free_bytes
    modelled_free = free_now + (freed if dry_run else 0)
    if not dry_run and freed:
        free_now = disk_free(config.clips_dir) if config.clips_dir.exists() else free_now
        modelled_free = free_now

    def over_budget() -> str | None:
        total = index.total_bytes() - (freed if dry_run else 0)
        if total > config.max_bytes:
            return f"archive is {total // 1_048_576} MB, cap is {config.max_bytes // 1_048_576} MB"
        if modelled_free < config.min_free_bytes:
            return f"{modelled_free // 1_048_576} MB free, floor is {config.min_free_bytes // 1_048_576} MB"
        return None

    unsaved_bytes = sum(r["size"] for r in index.oldest_unsaved(limit=1_000_000) if (r["camera_id"], r["id"]) not in claimed)
    if (reason := over_budget()) is not None and modelled_free < config.min_free_bytes and unsaved_bytes < (config.min_free_bytes - modelled_free):
        logger.warning(
            "retention: %s, and pruning every unsaved clip (%d MB) would not fix it; "
            "something other than the archive is filling the disk. Pruning nothing.",
            reason, unsaved_bytes // 1_048_576,
        )
        return freed

    while (reason := over_budget()) is not None:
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
        claimed.add((row["camera_id"], row["id"]))
        if dry_run:
            modelled_free += row["size"]
            continue
        index.prune(row["camera_id"], row["id"], reason="size", at=at)
        _delete_clip(config, row)
        modelled_free += row["size"]

    return freed
