"""The one file that holds this node's configuration.

Everything the operator sets lives in backend/config.json: the auth
credentials, the camera registry, and the settings the UI edits. This module is
the only place that knows the file exists — settings, cameras, auth, and export
all read it through here.

It deliberately knows nothing about the settings schema (importing
catcam.config.settings would be a cycle, since settings imports this module).
An empty "settings" block is normal; consumers fill their own defaults.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
CONFIG_FILE = BACKEND_DIR / "config.json"
LEGACY_SETTINGS_FILE = BACKEND_DIR / "settings.json"
LEGACY_CAMERAS_FILE = BACKEND_DIR / "cameras.json"

DEFAULT_USERNAME = "admin"


def default_document() -> dict[str, Any]:
    return {
        "auth": {"username": DEFAULT_USERNAME, "password": ""},
        "cameras": [],
        "settings": {},
    }


def _read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except Exception:
        logger.exception("Could not read %s", path)
        return None


def load() -> dict[str, Any]:
    """Return the whole config document, migrating from legacy files first.

    Never raises: a broken file degrades to defaults, which means an empty
    password, and fail-closed auth then limits the app to loopback.
    """
    migrate_if_needed()

    document = default_document()
    data = _read_json(CONFIG_FILE)
    if data is None:
        return document
    if not isinstance(data, dict):
        logger.error("Expected an object in %s, using defaults", CONFIG_FILE)
        return document

    auth = data.get("auth")
    if isinstance(auth, dict):
        username = auth.get("username")
        password = auth.get("password")
        document["auth"] = {
            "username": username if isinstance(username, str) and username else DEFAULT_USERNAME,
            "password": password if isinstance(password, str) else "",
        }
    cameras = data.get("cameras")
    if isinstance(cameras, list):
        document["cameras"] = cameras
    settings = data.get("settings")
    if isinstance(settings, dict):
        document["settings"] = settings
    return document


def save(document: dict[str, Any]) -> None:
    """Write the document atomically with owner-only permissions.

    Never raises: a failed write leaves the previous configuration in place,
    which matters because this file holds the camera password.
    """
    tmp_path = CONFIG_FILE.with_name(CONFIG_FILE.name + ".tmp")
    try:
        tmp_path.write_text(json.dumps(document, indent=2) + "\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, CONFIG_FILE)
    except Exception:
        logger.exception("Failed to write %s; previous configuration kept", CONFIG_FILE)
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            logger.exception("Could not clean up %s", tmp_path)


def migrate_if_needed() -> None:
    """Fold settings.json + cameras.json + the auth env vars into one file, once."""
    if CONFIG_FILE.exists():
        return

    document = default_document()
    document["auth"] = {
        "username": os.environ.get("CAMERA_USER") or DEFAULT_USERNAME,
        "password": os.environ.get("CAMERA_PASS") or "",
    }
    legacy_settings = _read_json(LEGACY_SETTINGS_FILE)
    if isinstance(legacy_settings, dict):
        document["settings"] = legacy_settings
    legacy_cameras = _read_json(LEGACY_CAMERAS_FILE)
    if isinstance(legacy_cameras, list):
        document["cameras"] = legacy_cameras

    save(document)
    if not CONFIG_FILE.exists():
        # The write failed; leave the legacy files alone so nothing is lost.
        return

    for legacy in (LEGACY_SETTINGS_FILE, LEGACY_CAMERAS_FILE):
        if not legacy.exists():
            continue
        try:
            legacy.rename(legacy.with_name(legacy.name + ".migrated"))
            logger.info("Migrated %s into %s", legacy.name, CONFIG_FILE.name)
        except Exception:
            logger.exception("Could not rename %s after migration", legacy)
