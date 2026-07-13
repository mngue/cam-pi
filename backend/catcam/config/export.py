from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from catcam.config.camera_registry import CAMERAS_FILE
from catcam.config.settings import SETTINGS_FILE, Settings


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        content = path.read_text()
    except FileNotFoundError:
        return fallback
    return json.loads(content)


def build_config_export(
    *,
    settings_file: Path = SETTINGS_FILE,
    cameras_file: Path = CAMERAS_FILE,
    exported_at: str | None = None,
) -> dict[str, Any]:
    """Build a portable snapshot of this node's settings and camera registry."""
    settings = _read_json(settings_file, Settings().to_dict())
    cameras = _read_json(cameras_file, [])
    if not isinstance(settings, dict):
        raise ValueError(f"Expected an object in {settings_file}")
    if not isinstance(cameras, list):
        raise ValueError(f"Expected a list in {cameras_file}")

    return {
        "version": 1,
        "exported_at": exported_at or datetime.now(UTC).isoformat(timespec="seconds"),
        "settings": settings,
        "cameras": cameras,
    }


def write_config_export(
    output: Path,
    *,
    settings_file: Path = SETTINGS_FILE,
    cameras_file: Path = CAMERAS_FILE,
    exported_at: str | None = None,
) -> Path:
    payload = build_config_export(
        settings_file=settings_file,
        cameras_file=cameras_file,
        exported_at=exported_at,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n")
    return output
