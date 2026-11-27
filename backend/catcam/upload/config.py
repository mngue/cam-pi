"""The "upload" block of the Pi's config.json.

    "upload": {
      "enabled": true,
      "url": "http://jupiter:8100",
      "camera_id": "pi4cam",
      "delete_after_upload": false,
      "keep_local_days": 2
    }

A top-level block, not part of "settings": the Settings modal never shows
or rewrites it, and store.py carries unknown blocks through a save. There
is no credential: jupiter identifies the Pi by its tailnet address.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from catcam.config import store

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UploadConfig:
    url: str
    camera_id: str
    delete_after_upload: bool = False
    keep_local_days: int = 2


def parse_upload_config(document: dict[str, Any]) -> UploadConfig | None:
    """None when the block is absent or disabled. A present but broken block
    is logged and treated as absent: a typo must never stop recording."""
    block = document.get("upload")
    if not isinstance(block, dict) or not block.get("enabled"):
        return None
    url = block.get("url")
    camera_id = block.get("camera_id")
    if not isinstance(url, str) or not url.strip() or not isinstance(camera_id, str) or not camera_id.strip():
        logger.error("config.json \"upload\" block needs a url and a camera_id; uploads are off")
        return None
    keep = block.get("keep_local_days", 2)
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
        logger.error("config.json upload.keep_local_days must be a non-negative integer; uploads are off")
        return None
    return UploadConfig(
        url=url.strip().rstrip("/"),
        camera_id=camera_id.strip(),
        delete_after_upload=bool(block.get("delete_after_upload", False)),
        keep_local_days=keep,
    )


def load_upload_config() -> UploadConfig | None:
    return parse_upload_config(store.load())
