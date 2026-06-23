from __future__ import annotations

import shutil
from pathlib import Path


def safe_recording_dir(recordings_dir: Path, recording_id: str) -> Path | None:
    """Return a direct child recording directory, or None for traversal attempts."""
    recordings_root = recordings_dir.resolve()
    candidate = (recordings_dir / recording_id).resolve()
    if candidate.parent != recordings_root:
        return None
    return candidate


def directory_size(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            total += child.stat().st_size
    return total


def remove_recording_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
