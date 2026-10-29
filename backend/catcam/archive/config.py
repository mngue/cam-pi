"""Where the archive keeps its data, and the settings that shape it.

The archive reads config.json itself rather than through catcam.config.store.
The store never raises: a missing or corrupt file degrades to defaults, which
is the right call for a camera node that must keep recording, and the wrong
one here. Running on defaults could mean an empty camera list, or a smaller
size cap than the operator set, and retention would then delete real clips.
A broken config stops the archive instead.

Only this package reads CATCAM_DATA_DIR in phase 1. Phase 2 teaches the whole
app the variable, and this helper moves to catcam.config.paths then.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[2]

GIB = 1024**3

#: Keys the archive block accepts, with their defaults. Anything else in the
#: block is ignored, so a typo can't silently change behavior.
DEFAULTS: dict[str, Any] = {
    "clips_dir": None,  # resolved to data_dir() / "clips"
    "max_age_days": 30,
    "max_bytes": 100 * GIB,
    "min_free_bytes": 20 * GIB,
    "analysis_grace_seconds": 900,
    "page_size": 200,
    "alert_after_hours": 6,
    # Phase 3: detection on jupiter.
    "detection_confidence": 0.5,
    "detection_threads": 2,
    "analysis_batch": 50,
    "model_path": None,  # resolved to BACKEND_DIR / "models" / "yolo11n.onnx"
}


class ArchiveConfigError(Exception):
    """config.json is missing, unreadable, or has no archive block."""


def data_dir() -> Path:
    """The directory holding config.json, archive.db and (by default) clips/.

    CATCAM_DATA_DIR when set, else backend/, so a dev checkout keeps today's
    layout and only jupiter's units point elsewhere.
    """
    value = os.environ.get("CATCAM_DATA_DIR")
    return Path(value).expanduser() if value else BACKEND_DIR


@dataclass(frozen=True)
class ArchiveConfig:
    data_dir: Path
    clips_dir: Path
    max_age_days: int
    max_bytes: int
    min_free_bytes: int
    analysis_grace_seconds: int
    page_size: int
    alert_after_hours: int
    ntfy_topic: str
    # Phase 3. Defaults here so the many test constructions needn't name them.
    detection_confidence: float = 0.5
    detection_threads: int = 2
    analysis_batch: int = 50
    model_path: Path = BACKEND_DIR / "models" / "yolo11n.onnx"
    notification_cooldown: int = 300

    @property
    def db_path(self) -> Path:
        return self.data_dir / "archive.db"

    @property
    def lock_path(self) -> Path:
        return self.data_dir / "archive.lock"

    @property
    def alert_state_path(self) -> Path:
        return self.data_dir / "alert-state.json"


def config_path() -> Path:
    return data_dir() / "config.json"


def _read_document(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text()
    except FileNotFoundError:
        raise ArchiveConfigError(f"{path} does not exist") from None
    except OSError as exc:
        raise ArchiveConfigError(f"{path} could not be read: {exc}") from exc
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise ArchiveConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise ArchiveConfigError(f"{path} must hold a JSON object")
    return document


def _float_setting(block: dict[str, Any], key: str, lo: float, hi: float) -> float:
    value = block.get(key, DEFAULTS[key])
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
        raise ArchiveConfigError(f"archive.{key} must be a number between {lo} and {hi}, got {value!r}")
    return float(value)


def _int_setting(block: dict[str, Any], key: str) -> int:
    value = block.get(key, DEFAULTS[key])
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ArchiveConfigError(f"archive.{key} must be a non-negative integer, got {value!r}")
    return value


def load_archive_config() -> tuple[ArchiveConfig, list[dict[str, Any]]]:
    """Return the archive settings and the camera list from config.json.

    Raises ArchiveConfigError rather than guessing. Cameras without a url are
    dropped: a node lists itself with an empty url, and the archive has no
    local camera.
    """
    base = data_dir()
    path = base / "config.json"
    document = _read_document(path)

    block = document.get("archive")
    if not isinstance(block, dict):
        raise ArchiveConfigError(f"{path} has no \"archive\" block")

    clips_dir = block.get("clips_dir")
    if clips_dir is None:
        clips_path = base / "clips"
    elif isinstance(clips_dir, str) and clips_dir:
        clips_path = Path(clips_dir).expanduser()
    else:
        raise ArchiveConfigError(f"archive.clips_dir must be a non-empty path, got {clips_dir!r}")

    settings = document.get("settings")
    topic = ""
    if isinstance(settings, dict) and isinstance(settings.get("ntfy_topic"), str):
        topic = settings["ntfy_topic"]
    topic = topic or os.environ.get("NTFY_TOPIC", "")

    config = ArchiveConfig(
        data_dir=base,
        clips_dir=clips_path,
        max_age_days=_int_setting(block, "max_age_days"),
        max_bytes=_int_setting(block, "max_bytes"),
        min_free_bytes=_int_setting(block, "min_free_bytes"),
        analysis_grace_seconds=_int_setting(block, "analysis_grace_seconds"),
        page_size=_int_setting(block, "page_size"),
        alert_after_hours=_int_setting(block, "alert_after_hours"),
        ntfy_topic=topic,
        detection_confidence=_float_setting(block, "detection_confidence", 0.0, 1.0),
        detection_threads=max(1, _int_setting(block, "detection_threads")),
        analysis_batch=max(1, _int_setting(block, "analysis_batch")),
        # Absolute, so a relative value can't resolve against the unit's cwd.
        model_path=Path(block["model_path"]).expanduser().resolve()
        if isinstance(block.get("model_path"), str) and block["model_path"]
        else BACKEND_DIR / "models" / "yolo11n.onnx",
        notification_cooldown=(
            int(settings["notification_cooldown"])
            if isinstance(settings, dict)
            and isinstance(settings.get("notification_cooldown"), int)
            and not isinstance(settings.get("notification_cooldown"), bool)
            else 300
        ),
    )

    cameras_raw = document.get("cameras")
    cameras: list[dict[str, Any]] = []
    if isinstance(cameras_raw, list):
        for camera in cameras_raw:
            if not isinstance(camera, dict) or not camera.get("url") or not camera.get("id"):
                continue
            cameras.append(camera)

    return config, cameras
