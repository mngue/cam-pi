from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from catcam.config import store
from catcam.config.settings import Settings


def build_config_export(
    *,
    document: dict[str, Any] | None = None,
    exported_at: str | None = None,
) -> dict[str, Any]:
    """Build a portable snapshot of this node's settings and camera registry.

    Only these two blocks are copied. A leftover "auth" block from an older
    config.json is deliberately not carried into a backup, since backups get
    copied around and a stale credential should not ride along.

    The read skips the migration: a backup command can be run by any user (or
    under sudo), and migrating there would leave a config.json the service user
    cannot read plus legacy files renamed out from under it.
    """
    document = store.load(migrate=False) if document is None else document
    settings = document.get("settings") or Settings().to_dict()
    cameras = document.get("cameras") or []

    return {
        "version": 1,
        "exported_at": exported_at or datetime.now(UTC).isoformat(timespec="seconds"),
        "settings": settings,
        "cameras": cameras,
    }


def write_config_export(
    output: Path,
    *,
    document: dict[str, Any] | None = None,
    exported_at: str | None = None,
) -> Path:
    payload = build_config_export(document=document, exported_at=exported_at)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n")
    return output
