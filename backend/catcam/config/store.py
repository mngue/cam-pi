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
import tempfile
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
CONFIG_FILE = BACKEND_DIR / "config.json"
LEGACY_SETTINGS_FILE = BACKEND_DIR / "settings.json"
LEGACY_CAMERAS_FILE = BACKEND_DIR / "cameras.json"

DEFAULT_USERNAME = "admin"

KNOWN_BLOCKS = ("auth", "cameras", "settings")

# Startup reaches this module from two threads at once: the lifespan hook
# checks camera health while the state machine's monitor thread reads the
# settings. Without this lock both can find config.json missing and run the
# one-shot migration, and the loser overwrites the winner's freshly migrated
# file with defaults after the legacy files have already been renamed away.
# Re-entrant because the public functions call each other's internals.
_lock = threading.RLock()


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


def _read_config() -> tuple[dict[str, Any] | None, bool]:
    """Return (document, unusable).

    `unusable` means the file is there but cannot be read or parsed as an
    object, which is the case where a save must not overwrite it.
    """
    try:
        text = CONFIG_FILE.read_text()
    except FileNotFoundError:
        return None, False
    except Exception:
        logger.exception("Could not read %s", CONFIG_FILE)
        return None, True
    try:
        data = json.loads(text)
    except Exception:
        logger.error("Could not parse %s", CONFIG_FILE, exc_info=True)
        return None, True
    if not isinstance(data, dict):
        logger.error("Expected an object in %s", CONFIG_FILE)
        return None, True
    return data, False


def load(migrate: bool = True) -> dict[str, Any]:
    """Return the whole config document, migrating from legacy files first.

    Pass `migrate=False` for read-only consumers such as the config export:
    the migration is irreversible and writes a mode 600 file owned by whoever
    runs it, which must not happen from a backup command.

    Never raises: a broken file degrades to defaults, which means an empty
    password, and fail-closed auth then limits the app to loopback.
    """
    with _lock:
        if migrate:
            _migrate_if_needed_locked()
        return _load_locked()


def _load_locked() -> dict[str, Any]:
    document = default_document()
    data, _ = _read_config()
    if data is None:
        return document

    # Keep anything we do not model — a hand-added key, or a block written by
    # a newer version — so a load/save round trip never silently drops it.
    for key, value in data.items():
        if key not in KNOWN_BLOCKS:
            document[key] = value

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
    with _lock:
        _save_locked(document)


def _save_locked(document: dict[str, Any]) -> None:
    _quarantine_unusable_config()
    try:
        _atomic_write(document)
    except Exception:
        logger.exception("Failed to write %s; previous configuration kept", CONFIG_FILE)


def _quarantine_unusable_config() -> None:
    """Move an unreadable config aside rather than letting a save destroy it.

    load() falls back to defaults when the file cannot be parsed, so the very
    next Save in the UI would otherwise write those defaults over the only
    copy of the password and the camera registry.
    """
    _, unusable = _read_config()
    if not unusable:
        return

    corrupt_path = CONFIG_FILE.with_name(CONFIG_FILE.name + ".corrupt")
    try:
        os.replace(CONFIG_FILE, corrupt_path)
    except Exception:
        logger.exception("Could not move the unreadable %s aside", CONFIG_FILE)
        return
    logger.error(
        "%s could not be read and was moved to %s before being rewritten from "
        "defaults. Recover the password and camera list from that file.",
        CONFIG_FILE,
        corrupt_path,
    )


def _atomic_write(document: dict[str, Any]) -> None:
    """Write through a same-directory temp file, then rename over the target.

    mkstemp creates the temp file mode 600, so the plaintext password is never
    briefly world-readable, and the unique name keeps two writers from
    interleaving into one file. The fsync matters on the Pi's SD card: without
    it a power cut can leave a present but zero-length config.json.
    """
    fd, tmp_name = tempfile.mkstemp(
        dir=str(CONFIG_FILE.parent), prefix=CONFIG_FILE.name + ".", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(json.dumps(document, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, CONFIG_FILE)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            logger.exception("Could not clean up %s", tmp_path)
        raise


def _build_migration_document() -> dict[str, Any]:
    """The document the legacy files and the auth env vars add up to."""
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
    return document


def migrate_if_needed() -> None:
    """Fold settings.json + cameras.json + the auth env vars into one file, once."""
    with _lock:
        _migrate_if_needed_locked()


def _migrate_if_needed_locked() -> None:
    if CONFIG_FILE.exists():
        return

    document = _build_migration_document()
    _save_locked(document)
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
