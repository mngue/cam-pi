# Consolidated Config File Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace `settings.json`, `cameras.json`, and the auth environment variables with one `backend/config.json` that the app owns.

**Architecture:** A new `catcam/config/store.py` is the only module that knows the file exists — it loads, atomically saves, and one-time migrates from the legacy files. `settings.py`, `camera_registry.py`, `middleware.py`, and `export.py` become consumers of the store. The `settings` block keeps today's flat keys verbatim, so the `/settings` API contract and the frontend are untouched.

**Tech Stack:** Python 3.13, FastAPI, pytest.

Spec: `docs/superpowers/specs/2026-08-10-consolidated-config-design.md`

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`
- The config document has exactly three top-level blocks: `auth` (object with `username`, `password`), `cameras` (list), `settings` (object with today's flat keys, unchanged).
- `auth.username` absent or empty means `"admin"`. `cameras` absent or empty means single-camera node.
- `CAMERA_USER` / `CAMERA_PASS` in the environment override the file's `auth` values when set.
- Every write is atomic: same-directory temp file, `chmod 600`, then `os.replace`. A failed write logs and leaves the previous file intact — it must never raise to the caller.
- A malformed config file logs and falls back to defaults (empty password). It must never raise at startup: under `Restart=on-failure` that would be a crash loop.
- Do not change the `/settings` API contract, `frontend/`, or any tuning constants in code.
- The port and bind host stay in `scripts/run.sh`.

---

### Task 1: The config store

**Files:**
- Create: `backend/catcam/config/store.py`
- Modify: `backend/tests/helpers.py` (append)
- Test: `backend/tests/test_config_store.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - `catcam.config.store.CONFIG_FILE: Path`, `LEGACY_SETTINGS_FILE: Path`, `LEGACY_CAMERAS_FILE: Path`, `DEFAULT_USERNAME = "admin"`
  - `default_document() -> dict` → `{"auth": {"username": "admin", "password": ""}, "cameras": [], "settings": {}}`
  - `load() -> dict` (runs the migration first, then reads; never raises)
  - `save(document: dict) -> None` (atomic, mode 600, never raises)
  - `migrate_if_needed() -> None`
  - `tests/helpers.py:isolated_config(monkeypatch, tmp_path) -> Path` — points all three module paths inside `tmp_path` and returns the config path

Note: `store.py` must NOT import `catcam.config.settings` — settings imports the store, and the reverse would be a cycle. The store knows nothing about the settings schema; an empty `settings` block is normal and consumers fill their own defaults.

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_config_store.py`:

```python
import json
import os

from catcam.config import store
from tests.helpers import isolated_config


def test_load_returns_defaults_when_no_file_exists(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)

    assert store.load() == {
        "auth": {"username": "admin", "password": ""},
        "cameras": [],
        "settings": {},
    }


def test_save_then_load_round_trips(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)
    document = {
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
        "settings": {"recording_duration": 45},
    }

    store.save(document)

    assert store.load() == document


def test_saved_file_is_not_world_readable(monkeypatch, tmp_path):
    """The file holds the camera password."""
    config_file = isolated_config(monkeypatch, tmp_path)

    store.save(store.default_document())

    assert os.stat(config_file).st_mode & 0o077 == 0


def test_failed_write_leaves_the_previous_file_intact(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    store.save({"auth": {"username": "admin", "password": "keep-me"}, "cameras": [], "settings": {}})

    def boom(src, dst):
        raise OSError("no space left on device")

    monkeypatch.setattr(store.os, "replace", boom)
    store.save(store.default_document())

    assert json.loads(config_file.read_text())["auth"]["password"] == "keep-me"
    assert list(tmp_path.glob("*.tmp")) == []


def test_malformed_file_falls_back_to_defaults(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text("{not json")

    assert store.load() == store.default_document()


def test_non_object_file_falls_back_to_defaults(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text('["a list"]')

    assert store.load() == store.default_document()


def test_missing_username_defaults_to_admin(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    config_file.write_text(json.dumps({"auth": {"password": "s3cret"}}))

    assert store.load()["auth"] == {"username": "admin", "password": "s3cret"}


def test_migration_folds_legacy_files_into_one_document(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)
    store.LEGACY_SETTINGS_FILE.write_text(json.dumps({"recording_duration": 45}))
    store.LEGACY_CAMERAS_FILE.write_text(json.dumps([{"id": "porch", "name": "Porch", "url": ""}]))
    monkeypatch.setenv("CAMERA_USER", "michael")
    monkeypatch.setenv("CAMERA_PASS", "from-env")

    document = store.load()

    assert document["settings"] == {"recording_duration": 45}
    assert document["cameras"] == [{"id": "porch", "name": "Porch", "url": ""}]
    assert document["auth"] == {"username": "michael", "password": "from-env"}
    assert config_file.exists()


def test_migration_renames_the_legacy_files(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)
    store.LEGACY_SETTINGS_FILE.write_text("{}")
    store.LEGACY_CAMERAS_FILE.write_text("[]")

    store.load()

    assert not store.LEGACY_SETTINGS_FILE.exists()
    assert not store.LEGACY_CAMERAS_FILE.exists()
    assert (tmp_path / "settings.json.migrated").exists()
    assert (tmp_path / "cameras.json.migrated").exists()


def test_migration_does_not_run_twice(monkeypatch, tmp_path):
    """A live config must never be overwritten by a stale legacy file."""
    isolated_config(monkeypatch, tmp_path)
    store.save({"auth": {"username": "admin", "password": "live"}, "cameras": [], "settings": {}})
    store.LEGACY_SETTINGS_FILE.write_text(json.dumps({"recording_duration": 99}))

    document = store.load()

    assert document["auth"]["password"] == "live"
    assert document["settings"] == {}
    assert store.LEGACY_SETTINGS_FILE.exists()


def test_migration_with_no_legacy_files_writes_defaults(monkeypatch, tmp_path):
    config_file = isolated_config(monkeypatch, tmp_path)

    store.load()

    assert json.loads(config_file.read_text()) == store.default_document()
```

- [ ] **Step 2: Add the test helper**

Append to `backend/tests/helpers.py`:

```python
def isolated_config(monkeypatch, tmp_path):
    """Point the config store at tmp_path so tests never touch the real files."""
    from catcam.config import store

    config_file = tmp_path / "config.json"
    monkeypatch.setattr(store, "CONFIG_FILE", config_file)
    monkeypatch.setattr(store, "LEGACY_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(store, "LEGACY_CAMERAS_FILE", tmp_path / "cameras.json")
    monkeypatch.delenv("CAMERA_USER", raising=False)
    monkeypatch.delenv("CAMERA_PASS", raising=False)
    return config_file
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_config_store.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'catcam.config.store'`

- [ ] **Step 4: Write the implementation**

Create `backend/catcam/config/store.py`:

```python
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
        document["auth"] = {
            "username": auth.get("username") or DEFAULT_USERNAME,
            "password": auth.get("password") or "",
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_config_store.py -v`
Expected: PASS (11 tests)

- [ ] **Step 6: Commit**

```bash
git add backend/catcam/config/store.py backend/tests/test_config_store.py backend/tests/helpers.py
git commit -m "feat(config): add the consolidated config store"
```

---

### Task 2: Settings read and write through the store

**Files:**
- Modify: `backend/catcam/config/settings.py` (`SETTINGS_FILE` constant, `Settings.save`, `_load_settings`)
- Test: `backend/tests/test_settings.py` (replace the `SETTINGS_FILE` monkeypatching)

**Interfaces:**
- Consumes: `store.load()`, `store.save(document)`, `tests/helpers.py:isolated_config` from Task 1.
- Produces: `catcam.config.settings.SETTINGS_FILE` is REMOVED. `Settings`, `get_settings()`, `VALIDATION_RANGES`, and the `/settings` API contract are unchanged.

- [ ] **Step 1: Update the tests to the new isolation**

In `backend/tests/test_settings.py`, add the import at the top of the file:

```python
from tests.helpers import isolated_config
```

Then in every test that currently monkeypatches `SETTINGS_FILE`, delete those two lines:

```python
    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", settings_file)
```

and replace them with:

```python
    isolated_config(monkeypatch, tmp_path)
```

There are five such tests (lines 20, 35, 54, 68, 90). Two of them later assert on
the saved file's contents by reading `settings_file`; change those assertions to
read the settings block out of the store instead:

```python
    from catcam.config import store

    assert store.load()["settings"]["pre_record_seconds"] == 10
```

Also append this test, which pins the behaviour the task exists for:

```python
def test_saved_settings_do_not_disturb_the_other_config_blocks(monkeypatch, tmp_path):
    """Saving from the UI must not wipe the password or the camera list."""
    from catcam.config import store
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    store.save({
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [{"id": "porch", "name": "Porch", "url": ""}],
        "settings": {},
    })

    Settings().update({"recording_duration": 45})

    document = store.load()
    assert document["auth"] == {"username": "michael", "password": "s3cret"}
    assert document["cameras"] == [{"id": "porch", "name": "Porch", "url": ""}]
    assert document["settings"]["recording_duration"] == 45
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_settings.py -v`
Expected: FAIL — the new test fails because `Settings.save` still writes `settings.json`, so the store document keeps an empty `settings` block.

- [ ] **Step 3: Rewrite the file access in settings.py**

In `backend/catcam/config/settings.py`, delete the `SETTINGS_FILE` constant and the `json` import if it becomes unused, and add the store import:

```python
from catcam.config import store
```

Replace the body of `Settings.save`:

```python
    def save(self):
        document = store.load()
        document["settings"] = self.to_dict()
        store.save(document)
        logger.info("Settings saved to %s", store.CONFIG_FILE)
```

Replace `_load_settings`:

```python
def _load_settings() -> Settings:
    data = store.load()["settings"]
    known_fields = {f.name for f in fields(Settings)}
    filtered = {k: v for k, v in data.items() if k in known_fields}
    try:
        return Settings(**filtered)
    except Exception:
        logger.exception("Invalid settings in %s, using defaults", store.CONFIG_FILE)
        return Settings()
```

Read-modify-write through `store.load()` is what keeps a Save from clobbering
`auth` and `cameras`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_settings.py -v`
Expected: PASS

- [ ] **Step 5: Check nothing else imports the removed constant**

Run: `cd backend && grep -rn "SETTINGS_FILE" catcam/ tests/ scripts/`
Expected: only `catcam/config/export.py` still references it — that is Task 5's job. If anything else appears, stop and report it.

- [ ] **Step 6: Commit**

```bash
git add backend/catcam/config/settings.py backend/tests/test_settings.py
git commit -m "refactor(config): read and write settings through the store"
```

---

### Task 3: Camera registry reads the store

**Files:**
- Modify: `backend/catcam/config/camera_registry.py:10-22`
- Test: `backend/tests/test_camera_registry.py`

**Interfaces:**
- Consumes: `store.load()`, `tests/helpers.py:isolated_config` from Task 1.
- Produces: `catcam.config.camera_registry.CAMERAS_FILE` is REMOVED. `load_cameras() -> list[dict]`, `local_camera_fallback()`, and `check_camera_health()` keep their signatures.

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_camera_registry.py`:

```python
from catcam.config import store
from catcam.config.camera_registry import load_cameras
from tests.helpers import isolated_config


def test_no_configured_cameras_means_single_camera_node(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)

    assert load_cameras() == []


def test_configured_cameras_come_from_the_store(monkeypatch, tmp_path):
    isolated_config(monkeypatch, tmp_path)
    cameras = [
        {"id": "porch", "name": "Porch", "url": "http://porch:8000"},
        {"id": "pi4cam", "name": "Cat Cam", "url": ""},
    ]
    document = store.default_document()
    document["cameras"] = cameras
    store.save(document)

    assert load_cameras() == cameras
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_camera_registry.py -v`
Expected: FAIL — `test_configured_cameras_come_from_the_store` returns `[]` because `load_cameras` still reads `cameras.json`.

- [ ] **Step 3: Write the implementation**

In `backend/catcam/config/camera_registry.py`, delete the `CAMERAS_FILE` constant and the now-unused `json` and `Path` imports, add `from catcam.config import store`, and replace `load_cameras`:

```python
def load_cameras() -> list[dict]:
    """Configured camera nodes; empty means this Pi is a single-camera node."""
    return store.load()["cameras"]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_camera_registry.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add backend/catcam/config/camera_registry.py backend/tests/test_camera_registry.py
git commit -m "refactor(config): read the camera registry from the store"
```

---

### Task 4: Auth reads the store with an environment override

**Files:**
- Modify: `backend/catcam/api/middleware.py:15-17` (`_configured_credentials`)
- Test: `backend/tests/test_auth_middleware.py` (append)

**Interfaces:**
- Consumes: `store.load()` and `tests/helpers.py:isolated_config` from Task 1. The existing module-level `DEFAULT_USER = "admin"` in `middleware.py` stays as the last-resort fallback.
- Produces: `_configured_credentials() -> tuple[str, str]` keeps its signature. `BasicAuthMiddleware` behaviour is unchanged apart from where credentials come from.

The existing tests in this file set `CAMERA_PASS` in the environment, which still
works because the environment wins. Do not change them.

- [ ] **Step 1: Write the failing tests**

Append to `backend/tests/test_auth_middleware.py`:

```python
def test_credentials_come_from_the_config_file(app, monkeypatch, tmp_path):
    from catcam.config import store
    from tests.helpers import isolated_config

    isolated_config(monkeypatch, tmp_path)
    document = store.default_document()
    document["auth"] = {"username": "michael", "password": "from-file"}
    store.save(document)

    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("michael", "from-file")).status_code == 200
    assert client.get("/status", headers=_auth("admin", "from-file")).status_code == 401


def test_environment_overrides_the_config_file(app, monkeypatch, tmp_path):
    from catcam.config import store
    from tests.helpers import isolated_config

    isolated_config(monkeypatch, tmp_path)
    document = store.default_document()
    document["auth"] = {"username": "admin", "password": "from-file"}
    store.save(document)
    monkeypatch.setenv("CAMERA_PASS", "from-env")

    client = client_at(app, LAN)

    assert client.get("/status", headers=_auth("admin", "from-env")).status_code == 200
    assert client.get("/status", headers=_auth("admin", "from-file")).status_code == 401


def test_empty_password_in_the_file_still_fails_closed(app, monkeypatch, tmp_path):
    from tests.helpers import isolated_config

    isolated_config(monkeypatch, tmp_path)

    assert client_at(app, LAN).get("/status").status_code == 401
    assert client_at(app, LOOPBACK).get("/status").status_code == 200
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_auth_middleware.py -v`
Expected: FAIL — `test_credentials_come_from_the_config_file` gets 401 for the correct file credentials, because the middleware only reads the environment.

- [ ] **Step 3: Write the implementation**

In `backend/catcam/api/middleware.py`, add the import:

```python
from catcam.config import store
```

and replace `_configured_credentials`:

```python
def _configured_credentials() -> tuple[str, str]:
    """Read credentials on every request so rotating them needs no restart.

    The config file is the normal source; the environment variables override it
    so an existing systemd unit keeps working and a one-off override stays
    possible.
    """
    auth = store.load()["auth"]
    user = os.environ.get("CAMERA_USER") or auth["username"] or DEFAULT_USER
    password = os.environ.get("CAMERA_PASS") or auth["password"]
    return user, password
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_auth_middleware.py -v`
Expected: PASS (15 tests)

- [ ] **Step 5: Commit**

```bash
git add backend/catcam/api/middleware.py backend/tests/test_auth_middleware.py
git commit -m "feat(auth): read credentials from the config file"
```

---

### Task 5: Export the consolidated file

**Files:**
- Modify: `backend/catcam/config/export.py` (whole file)
- Test: `backend/tests/test_config_export.py` (whole file)

**Interfaces:**
- Consumes: `store.load()`, `tests/helpers.py:isolated_config` from Task 1; the removed `SETTINGS_FILE` / `CAMERAS_FILE` constants from Tasks 2 and 3.
- Produces: `build_config_export(*, document: dict | None = None, exported_at: str | None = None) -> dict` and `write_config_export(output: Path, *, document: dict | None = None, exported_at: str | None = None) -> Path`. The exported payload keeps `version`, `exported_at`, `settings`, and `cameras` keys so existing backups stay readable.

The export must NOT include `auth`: a backup file is copied around and pasted
into issues, and the password does not belong in it. `scripts/export_config.py`
needs no change — it only calls `write_config_export(args.output)`.

- [ ] **Step 1: Write the failing tests**

Replace the contents of `backend/tests/test_config_export.py`:

```python
import json

from catcam.config import store
from tests.helpers import isolated_config


def test_export_reads_settings_and_cameras_from_the_store(monkeypatch, tmp_path):
    from catcam.config.export import build_config_export

    isolated_config(monkeypatch, tmp_path)
    store.save({
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
        "settings": {"recording_duration": 45},
    })

    payload = build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert payload == {
        "version": 1,
        "exported_at": "2026-07-13T12:00:00+00:00",
        "settings": {"recording_duration": 45},
        "cameras": [{"id": "porch", "name": "Porch", "url": "http://porch"}],
    }


def test_export_never_contains_the_password(monkeypatch, tmp_path):
    """Backups get copied around; the credential must not ride along."""
    from catcam.config.export import build_config_export

    isolated_config(monkeypatch, tmp_path)
    store.save({
        "auth": {"username": "michael", "password": "s3cret"},
        "cameras": [],
        "settings": {},
    })

    payload = build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert "auth" not in payload
    assert "s3cret" not in json.dumps(payload)


def test_export_uses_settings_defaults_when_nothing_is_configured(monkeypatch, tmp_path):
    from catcam.config.export import build_config_export

    isolated_config(monkeypatch, tmp_path)

    payload = build_config_export(exported_at="2026-07-13T12:00:00+00:00")

    assert payload["settings"]["recording_duration"] == 30
    assert payload["cameras"] == []


def test_write_config_export_writes_json_file(monkeypatch, tmp_path):
    from catcam.config.export import write_config_export

    isolated_config(monkeypatch, tmp_path)
    output = tmp_path / "backup.json"

    write_config_export(output, exported_at="2026-07-13T12:00:00+00:00")

    assert json.loads(output.read_text())["version"] == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_config_export.py -v`
Expected: FAIL — `ImportError` on `SETTINGS_FILE` / `CAMERAS_FILE`, which Tasks 2 and 3 removed, or a `TypeError` on the removed keyword arguments.

- [ ] **Step 3: Write the implementation**

Replace `backend/catcam/config/export.py`:

```python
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

    The auth block is deliberately excluded: backups get copied around, and the
    camera password does not belong in one.
    """
    document = store.load() if document is None else document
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_config_export.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Run the full backend suite**

Run: `cd backend && uv run pytest -v`
Expected: PASS — every test, no regressions.

- [ ] **Step 6: Commit**

```bash
git add backend/catcam/config/export.py backend/tests/test_config_export.py
git commit -m "refactor(config): export from the consolidated store"
```

---

### Task 6: Ignore the file and document it

**Files:**
- Modify: `.gitignore`
- Modify: `AGENTS.md` (`CLAUDE.md` is a symlink to it — edit `AGENTS.md`)
- Modify: `README.md` (the config backup section around line 25)

**Interfaces:**
- Consumes: behaviour from Tasks 1-5.
- Produces: nothing code-facing.

- [ ] **Step 1: Ignore the config file**

In `.gitignore`, next to the existing `backend/settings.json` and `backend/cameras.json` lines, add:

```gitignore
backend/config.json
backend/config.json.tmp
backend/settings.json.migrated
backend/cameras.json.migrated
```

Verify: `git check-ignore -v backend/config.json` must print a match.

- [ ] **Step 2: Document the file in AGENTS.md**

In the "Key Configuration" section, replace the two lines about the camera registry and the auth environment variables with:

```markdown
- Config file: `backend/config.json` holds everything an operator sets — `auth` (`username`, `password`), `cameras` (empty means single-camera node), and `settings` (the flat keys the Settings modal edits). Git-ignored, written mode 600, owned by the app: the whole file is rewritten on Save, so comments do not survive. Managed by `catcam/config/store.py`, the only module that touches it
- Auth: `BasicAuthMiddleware` (`catcam/api/middleware.py`) guards every route, including the frontend. Credentials come from `config.json`; `CAMERA_USER`/`CAMERA_PASS` in the environment override it when set. Read per request, so rotating them needs no restart — though a systemd `Environment=` change still needs `daemon-reload` plus a restart. It **fails closed**: with no password configured the app answers only on loopback. Route tests must send credentials or use `tests/helpers.py:loopback_client`
- Legacy `settings.json` and `cameras.json` are folded into `config.json` on first start and renamed `*.migrated`. The migration runs only when `config.json` is absent
```

- [ ] **Step 3: Update the backup section in README.md**

The `make export-config` backup still writes `backend/catcam-config.json` and still contains only `settings` and `cameras`. Add one sentence after the existing description:

```markdown
The backup deliberately excludes the auth credentials, so restoring it does not
carry a password between machines.
```

- [ ] **Step 4: Commit**

```bash
git add .gitignore AGENTS.md README.md
git commit -m "docs: describe the consolidated config file"
```

---

## Verification

After Task 6, from `backend/`:

```bash
uv run pytest -v
```

All tests must pass. Then verify the real migration on this Pi, which currently
has a live `settings.json`, a `CAMERA_PASS` in its systemd unit, and no
`cameras.json`:

```bash
cd /home/michael/dev/cam-pi
sudo systemctl restart catcam && sleep 5
ls -l backend/config.json backend/settings.json.migrated
stat -c '%a' backend/config.json          # expect 600
curl -s -o /dev/null -w '%{http_code}\n' -u "admin:$CAMERA_PASS" http://127.0.0.1:8000/status
```

Expect `config.json` present at mode 600, `settings.json` renamed, and the
authenticated request returning 200. The password still comes from the systemd
environment at this point; moving it into the file is a follow-up the operator
does by hand.
