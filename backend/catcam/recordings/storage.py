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
    """Sum sizes of immediate files plus one subdirectory level."""
    total = 0
    for entry in path.iterdir():
        try:
            if entry.is_file():
                total += entry.stat().st_size
            elif entry.is_dir():
                total += sum(child.stat().st_size for child in entry.iterdir() if child.is_file())
        except FileNotFoundError:
            continue
    return total


def remove_recording_dir(path: Path) -> None:
    shutil.rmtree(path)
