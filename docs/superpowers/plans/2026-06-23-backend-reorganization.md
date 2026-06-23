# Backend Reorganization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the Cat Cam backend into a `catcam` package and split large root modules by responsibility while preserving runtime behavior.

**Architecture:** The backend becomes a package-based FastAPI app exposed as `catcam.app:app`. The package is divided into API routes, camera hardware/audio/output helpers, config, monitoring, recordings persistence/storage, and state orchestration. Existing API routes, generated runtime file locations, recording layout, and settings behavior remain stable.

**Tech Stack:** Python 3.13, FastAPI, pytest, uv, Picamera2 on Raspberry Pi, OpenCV, SQLite, psutil, FFmpeg/arecord.

---

## Scope Check

This plan covers one cohesive refactor: backend package reorganization. It touches multiple domains, but each task is a migration step that preserves behavior and keeps tests runnable.

## File Structure

Create and modify these files:

- Create: `backend/catcam/__init__.py`
- Create: `backend/catcam/app.py`
- Create: `backend/catcam/api/__init__.py`
- Create: `backend/catcam/api/middleware.py`
- Create: `backend/catcam/api/static.py`
- Create: `backend/catcam/api/routes/__init__.py`
- Create: `backend/catcam/api/routes/cameras.py`
- Create: `backend/catcam/api/routes/recordings.py`
- Create: `backend/catcam/api/routes/resources.py`
- Create: `backend/catcam/api/routes/settings.py`
- Create: `backend/catcam/api/routes/status.py`
- Create: `backend/catcam/api/routes/stream.py`
- Create: `backend/catcam/camera/__init__.py`
- Create: `backend/catcam/camera/audio.py`
- Create: `backend/catcam/camera/hardware.py`
- Create: `backend/catcam/camera/outputs.py`
- Create: `backend/catcam/camera/service.py`
- Create: `backend/catcam/config/__init__.py`
- Create: `backend/catcam/config/camera_registry.py`
- Create: `backend/catcam/config/settings.py`
- Create: `backend/catcam/monitoring/__init__.py`
- Create: `backend/catcam/monitoring/detection.py`
- Create: `backend/catcam/monitoring/health.py`
- Create: `backend/catcam/monitoring/motion.py`
- Create: `backend/catcam/monitoring/resource_repository.py`
- Create: `backend/catcam/monitoring/resources.py`
- Create: `backend/catcam/recordings/__init__.py`
- Create: `backend/catcam/recordings/indexing.py`
- Create: `backend/catcam/recordings/repository.py`
- Create: `backend/catcam/recordings/storage.py`
- Create: `backend/catcam/state/__init__.py`
- Create: `backend/catcam/state/machine.py`
- Create: `backend/catcam/state/notifications.py`
- Create: `backend/tests/test_package_boundaries.py`
- Modify: `backend/tests/conftest.py`
- Modify: `backend/tests/test_camera_preroll.py`
- Modify: `backend/tests/test_detection.py`
- Modify: `backend/tests/test_health.py`
- Modify: `backend/tests/test_resource_monitor.py`
- Modify: `backend/tests/test_settings.py`
- Modify: `backend/tests/test_state_preroll.py`
- Modify: `backend/tests/test_state_storage.py`
- Modify: `backend/tests/test_status_health.py`
- Modify: `backend/scripts/index_recordings.py`
- Modify: `Makefile`
- Modify: `scripts/run.sh`
- Modify: `README.md`
- Delete after migration: `backend/camera.py`
- Delete after migration: `backend/db.py`
- Delete after migration: `backend/detection.py`
- Delete after migration: `backend/health.py`
- Delete after migration: `backend/main.py`
- Delete after migration: `backend/motion.py`
- Delete after migration: `backend/resource_monitor.py`
- Delete after migration: `backend/settings.py`
- Delete after migration: `backend/state.py`

---

### Task 1: Create Package Skeleton And Move Small Modules

**Files:**
- Create: package `__init__.py` files listed above
- Move: `backend/settings.py` to `backend/catcam/config/settings.py`
- Move: `backend/motion.py` to `backend/catcam/monitoring/motion.py`
- Move: `backend/detection.py` to `backend/catcam/monitoring/detection.py`
- Move: `backend/health.py` to `backend/catcam/monitoring/health.py`
- Move: `backend/resource_monitor.py` to `backend/catcam/monitoring/resources.py`
- Modify: `backend/tests/conftest.py`
- Modify: tests that import moved modules directly

- [ ] **Step 1: Create package directories and marker files**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
mkdir -p backend/catcam/api/routes backend/catcam/camera backend/catcam/config backend/catcam/monitoring backend/catcam/recordings backend/catcam/state
touch backend/catcam/__init__.py backend/catcam/api/__init__.py backend/catcam/api/routes/__init__.py backend/catcam/camera/__init__.py backend/catcam/config/__init__.py backend/catcam/monitoring/__init__.py backend/catcam/recordings/__init__.py backend/catcam/state/__init__.py
```

Expected: command exits 0.

- [ ] **Step 2: Move the small modules**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git mv backend/settings.py backend/catcam/config/settings.py
git mv backend/motion.py backend/catcam/monitoring/motion.py
git mv backend/detection.py backend/catcam/monitoring/detection.py
git mv backend/health.py backend/catcam/monitoring/health.py
git mv backend/resource_monitor.py backend/catcam/monitoring/resources.py
```

Expected: command exits 0.

- [ ] **Step 3: Update test import roots**

Replace `backend/tests/conftest.py` with:

```python
import sys
from pathlib import Path

# Ensure backend/ package modules are importable when pytest runs from backend/.
sys.path.insert(0, str(Path(__file__).parent.parent))
```

Expected: `backend/` remains on `sys.path`, so `catcam` imports work.

- [ ] **Step 4: Update direct imports in tests for moved modules**

Apply these replacements in `backend/tests`:

```text
from detection import Detection, SubjectDetector
```

becomes:

```text
from catcam.monitoring.detection import Detection, SubjectDetector
```

```text
import health
```

becomes:

```text
from catcam.monitoring import health
```

```text
from health import build_health_snapshot
```

becomes:

```text
from catcam.monitoring.health import build_health_snapshot
```

```text
import resource_monitor
```

becomes:

```text
from catcam.monitoring import resources as resource_monitor
```

```text
import settings
```

becomes:

```text
from catcam.config import settings
```

```text
from settings import Settings
```

becomes:

```text
from catcam.config.settings import Settings
```

Expected: no test imports reference root `settings`, `motion`, `detection`, `health`, or `resource_monitor`.

- [ ] **Step 5: Run focused tests**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v tests/test_detection.py tests/test_health.py tests/test_resource_monitor.py tests/test_settings.py
```

Expected: all selected tests pass.

- [ ] **Step 6: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend/catcam backend/tests
git commit -m "refactor: move small backend modules into package"
```

Expected: commit succeeds.

---

### Task 2: Split Recording And Resource Persistence

**Files:**
- Move and split: `backend/db.py`
- Create: `backend/catcam/recordings/repository.py`
- Create: `backend/catcam/recordings/indexing.py`
- Create: `backend/catcam/recordings/storage.py`
- Create: `backend/catcam/monitoring/resource_repository.py`
- Modify: `backend/scripts/index_recordings.py`
- Modify: state and tests only for import paths where needed

- [ ] **Step 1: Move `db.py` to the recording repository**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git mv backend/db.py backend/catcam/recordings/repository.py
```

Expected: command exits 0.

- [ ] **Step 2: Extract resource sample persistence**

In `backend/catcam/recordings/repository.py`, move the complete existing bodies of these functions and any helper imports they require into `backend/catcam/monitoring/resource_repository.py`:

```text
insert_resource_sample(sample: dict) -> None
list_resource_samples(since: str | None = None, limit: int = 0) -> list[dict]
prune_resource_samples(before: str) -> None
```

Also move access to the shared SQLite connection through explicit imports from the repository module:

```python
from catcam.recordings.repository import _require_conn
```

Expected: `resource_repository.py` contains only resource sample insert/list/prune functions and uses `_require_conn()` for DB access.

- [ ] **Step 3: Extract recording directory indexing**

Move the complete existing bodies of these functions from `backend/catcam/recordings/repository.py` into `backend/catcam/recordings/indexing.py`:

```text
_dir_size(rec_dir: Path) -> int
index_recording_dir(rec_dir: Path) -> bool
```

Add these imports to `indexing.py`:

```python
from __future__ import annotations

import json
import logging
from pathlib import Path

from catcam.recordings.repository import insert_recording, update_analysis
```

Expected: `indexing.py` indexes one recording directory and delegates DB writes to `recordings.repository`.

- [ ] **Step 4: Create recording storage helpers**

Create `backend/catcam/recordings/storage.py`:

```python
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
```

Expected: storage helpers are pure filesystem helpers with no FastAPI or SQLite imports.

- [ ] **Step 5: Update import paths for repository use**

Replace imports that reference root `db`:

```python
import db
```

with:

```python
from catcam.recordings import repository as db
```

Replace script import:

```python
import db  # noqa: E402
```

with:

```python
from catcam.recordings import indexing, repository  # noqa: E402
```

In `backend/scripts/index_recordings.py`, replace calls shaped like this:

```python
db.init_db(db_path)
db.index_recording_dir(rec_dir)
db.close_db()
```

with:

```python
repository.init_db(db_path)
indexing.index_recording_dir(rec_dir)
repository.close_db()
```

Expected: no source file imports root `db`.

- [ ] **Step 6: Update resource sample calls**

In the state machine module that still exists at this point, replace:

```python
db.insert_resource_sample(sample)
db.list_resource_samples(since=since, limit=limit)
db.prune_resource_samples(before)
```

with:

```python
resource_repository.insert_resource_sample(sample)
resource_repository.list_resource_samples(since=since, limit=limit)
resource_repository.prune_resource_samples(before)
```

and add:

```python
from catcam.monitoring import resource_repository
```

Expected: recording repository no longer exposes resource sample functions.

- [ ] **Step 7: Run persistence tests**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v tests/test_state_storage.py tests/test_resource_monitor.py
```

Expected: all selected tests pass.

- [ ] **Step 8: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend/catcam backend/scripts backend/tests
git commit -m "refactor: split backend persistence modules"
```

Expected: commit succeeds.

---

### Task 3: Split Camera Module Behind A Public Facade

**Files:**
- Move: `backend/camera.py` to `backend/catcam/camera/service.py`
- Create: `backend/catcam/camera/audio.py`
- Create: `backend/catcam/camera/outputs.py`
- Create: `backend/catcam/camera/hardware.py`
- Modify: `backend/catcam/camera/__init__.py`
- Modify: tests that fake or import camera symbols

- [ ] **Step 1: Move camera implementation to service module**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git mv backend/camera.py backend/catcam/camera/service.py
```

Expected: command exits 0.

- [ ] **Step 2: Update camera service imports**

In `backend/catcam/camera/service.py`, replace:

```python
from settings import get_settings
```

with:

```python
from catcam.config.settings import get_settings
```

Expected: camera service imports settings through the package.

- [ ] **Step 3: Extract audio helpers**

Move these constants, globals, class, and complete function/class bodies from `service.py` into `backend/catcam/camera/audio.py`:

```text
AUDIO_DEVICE
AUDIO_SYNC_SECONDS
AUDIO_PREROLL_ADVANCE_SECONDS
AUDIO_SAMPLE_RATE
AUDIO_CHANNELS
AUDIO_SAMPLE_WIDTH_BYTES
AUDIO_AVAILABLE_TTL_SECONDS
_audio_available_lock
_audio_available_cache
AudioRingBuffer
_alsa_device_exists(device: str) -> bool
_cached_audio_available(now: float, probe: Callable[[str], bool]) -> bool
is_audio_available() -> bool
_write_pcm_wav(filepath: Path, pcm: bytes)
_advance_pcm_audio(pcm: bytes, seconds: float) -> bytes
```

Add required imports to `audio.py`:

```python
from __future__ import annotations

import logging
from collections import deque
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Callable
import wave

import prctl
```

In `service.py`, import the moved names:

```python
from catcam.camera.audio import (
    AUDIO_DEVICE,
    AUDIO_PREROLL_ADVANCE_SECONDS,
    AudioRingBuffer,
    _advance_pcm_audio,
    _write_pcm_wav,
    is_audio_available,
)
```

Expected: audio ring buffer tests still exercise the same behavior through moved functions.

- [ ] **Step 4: Extract FFmpeg output helpers**

Move `AlsaFfmpegOutput`, `_create_recording_output()`, and `_mux_audio_into_mp4()` from `service.py` into `backend/catcam/camera/outputs.py`.

Add imports to `outputs.py`:

```python
from __future__ import annotations

from pathlib import Path
import subprocess

from picamera2.outputs import FfmpegOutput

from catcam.camera.audio import AUDIO_DEVICE, AUDIO_SYNC_SECONDS, _write_pcm_wav, is_audio_available
```

In `service.py`, import:

```python
from catcam.camera.outputs import _create_recording_output, _mux_audio_into_mp4
```

Expected: `service.py` no longer imports `FfmpegOutput` directly.

- [ ] **Step 5: Extract hardware helpers**

Move `CameraStartError`, `_is_unregistered_encoder_stop_error()`, `_pick_sensor_mode()`, and `_pick_resolution()` from `service.py` into `backend/catcam/camera/hardware.py`.

Add imports to `hardware.py`:

```python
from __future__ import annotations

from picamera2 import Picamera2
```

In `service.py`, import:

```python
from catcam.camera.hardware import (
    CameraStartError,
    _is_unregistered_encoder_stop_error,
    _pick_resolution,
    _pick_sensor_mode,
)
```

Expected: `service.py` still contains `PreRollCleanupError`, `Camera`, and `get_camera()`.

- [ ] **Step 6: Create public camera facade**

Replace `backend/catcam/camera/__init__.py` with:

```python
from catcam.camera.audio import is_audio_available
from catcam.camera.hardware import CameraStartError
from catcam.camera.service import Camera, PreRollCleanupError, get_camera

__all__ = [
    "Camera",
    "CameraStartError",
    "PreRollCleanupError",
    "get_camera",
    "is_audio_available",
]
```

Expected: other modules can import `from catcam.camera import get_camera`.

- [ ] **Step 7: Update camera imports elsewhere**

Replace:

```python
from camera import get_camera
```

with:

```python
from catcam.camera import get_camera
```

Replace direct `camera` module imports in camera tests with either:

```python
from catcam.camera import service as camera
```

or:

```python
import catcam.camera.service as camera
```

Expected: no source or test file imports root `camera`.

- [ ] **Step 8: Run camera tests**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v tests/test_camera_preroll.py
```

Expected: all camera pre-roll tests pass.

- [ ] **Step 9: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend/catcam backend/tests
git commit -m "refactor: split camera module"
```

Expected: commit succeeds.

---

### Task 4: Split State Machine And Notifications

**Files:**
- Move: `backend/state.py` to `backend/catcam/state/machine.py`
- Create: `backend/catcam/state/notifications.py`
- Modify: `backend/catcam/state/__init__.py`
- Modify: tests that fake or import state symbols

- [ ] **Step 1: Move state implementation**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git mv backend/state.py backend/catcam/state/machine.py
```

Expected: command exits 0.

- [ ] **Step 2: Update state imports**

In `backend/catcam/state/machine.py`, replace the old root imports:

```python
import db
from camera import get_camera
from detection import get_detector
from motion import MotionDetector
from settings import get_settings
```

with:

```python
from catcam.camera import get_camera
from catcam.config.settings import get_settings
from catcam.monitoring import resource_repository
from catcam.monitoring.detection import get_detector
from catcam.monitoring.motion import MotionDetector
from catcam.monitoring.resources import (
    build_daily_ntfy_digest,
    build_daily_resource_report,
    build_resource_sample,
    build_resource_summary,
)
from catcam.recordings import repository as db
from catcam.recordings import storage
```

Expected: state imports all dependencies through package paths.

- [ ] **Step 3: Extract notification helpers**

Create `backend/catcam/state/notifications.py`:

```python
from __future__ import annotations

import logging
import urllib.request

logger = logging.getLogger(__name__)


def send_ntfy_message(topic: str, title: str, message: str, tags: str | None = None) -> None:
    request = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
        data=message.encode("utf-8"),
        method="POST",
        headers={"Title": title},
    )
    if tags:
        request.add_header("Tags", tags)
    try:
        urllib.request.urlopen(request, timeout=10)
    except Exception as exc:
        logger.warning("Failed to send ntfy notification: %s", exc)
```

In `machine.py`, replace inline `urllib.request.Request` / `urllib.request.urlopen` notification blocks with:

```python
send_ntfy_message(topic, title, message, tags=tags)
```

and import:

```python
from catcam.state.notifications import send_ntfy_message
```

Expected: notification sending behavior remains best-effort and warning-only on failure.

- [ ] **Step 4: Delegate safe path checks to recording storage**

Where state computes safe recording directories or directory sizes, use:

```python
storage.safe_recording_dir(self.recordings_dir, recording_id)
storage.directory_size(recording_dir)
storage.remove_recording_dir(recording_dir)
```

Expected: state no longer owns generic recording filesystem helpers.

- [ ] **Step 5: Create public state facade**

Replace `backend/catcam/state/__init__.py` with:

```python
from catcam.state.machine import CameraState, CameraStateMachine, get_state_machine

__all__ = ["CameraState", "CameraStateMachine", "get_state_machine"]
```

Expected: other modules can import `from catcam.state import get_state_machine`.

- [ ] **Step 6: Update state imports in tests and app code**

Replace:

```python
from state import CameraStateMachine
from state import CameraState
from state import get_state_machine
import state
```

with the matching package imports:

```python
from catcam.state import CameraStateMachine
from catcam.state import CameraState
from catcam.state import get_state_machine
from catcam.state import machine as state
```

Expected: no source or test file imports root `state`.

- [ ] **Step 7: Run state tests**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v tests/test_state_preroll.py tests/test_state_storage.py
```

Expected: all selected tests pass.

- [ ] **Step 8: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend/catcam backend/tests
git commit -m "refactor: split state machine module"
```

Expected: commit succeeds.

---

### Task 5: Split FastAPI App Into App Factory And Routers

**Files:**
- Move: `backend/main.py` to `backend/catcam/app.py`
- Create: all `backend/catcam/api/*` modules
- Create: `backend/catcam/config/camera_registry.py`
- Modify: `backend/tests/test_status_health.py`

- [ ] **Step 1: Move FastAPI entrypoint**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git mv backend/main.py backend/catcam/app.py
```

Expected: command exits 0.

- [ ] **Step 2: Extract basic auth middleware**

Create `backend/catcam/api/middleware.py`:

```python
from __future__ import annotations

import base64
import os
import secrets

from fastapi.requests import Request
from fastapi.responses import Response
from starlette.middleware.base import BaseHTTPMiddleware


_AUTH_USER = os.environ.get("CAMERA_USER", "admin")
_AUTH_PASS = os.environ.get("CAMERA_PASS", "")


class BasicAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not _AUTH_PASS:
            return await call_next(request)
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:]).decode()
                user, _, password = decoded.partition(":")
                if secrets.compare_digest(user, _AUTH_USER) and secrets.compare_digest(password, _AUTH_PASS):
                    return await call_next(request)
            except Exception:
                pass
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Cat Cam"'},
        )
```

Remove `BasicAuthMiddleware`, `_AUTH_USER`, and `_AUTH_PASS` from `app.py`, and import:

```python
from catcam.api.middleware import BasicAuthMiddleware
```

Expected: auth behavior is unchanged.

- [ ] **Step 3: Extract camera registry**

Create `backend/catcam/config/camera_registry.py`:

```python
from __future__ import annotations

import json
import logging
import socket
from pathlib import Path

import httpx

CAMERAS_FILE = Path(__file__).resolve().parents[2] / "cameras.json"

logger = logging.getLogger(__name__)


def load_cameras() -> list[dict]:
    if CAMERAS_FILE.exists():
        try:
            return json.loads(CAMERAS_FILE.read_text())
        except json.JSONDecodeError:
            return []
    return []


def local_camera_fallback() -> list[dict]:
    hostname = socket.gethostname()
    return [{"id": hostname, "name": hostname, "url": ""}]


async def check_camera_health() -> None:
    cameras = load_cameras()
    if not cameras:
        logger.debug("No cameras.json found, running as single camera")
        return

    logger.info("Checking health of %d configured camera(s)", len(cameras))
    async with httpx.AsyncClient(timeout=5.0) as client:
        for cam in cameras:
            name = cam.get("name", cam.get("id", "unknown"))
            url = cam.get("url", "")
            if not url:
                logger.info("  %-20s (local)  OK", name)
                continue
            try:
                resp = await client.get(f"{url}/status")
                resp.raise_for_status()
                data = resp.json()
                logger.info("  %-20s %s  OK  mode=%s", name, url, data.get("mode"))
            except Exception as exc:
                logger.warning("  %-20s %s  UNREACHABLE  %s", name, url, exc)
```

Remove `_load_cameras()` and `_check_camera_health()` from `app.py`.

Expected: camera registry file remains `backend/cameras.json`.

- [ ] **Step 4: Extract stream routes**

Create `backend/catcam/api/routes/stream.py`:

```python
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import Response, StreamingResponse

from catcam.camera import get_camera
from catcam.state import get_state_machine

router = APIRouter()


def _generate_mjpeg():
    state_machine = get_state_machine()
    camera = get_camera()
    state_machine.viewer_connected()

    try:
        camera.start()
        for frame in camera.stream_frames():
            state_machine.viewer_heartbeat()
            yield (b"--frame\r\n" b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
    finally:
        state_machine.viewer_disconnected()


@router.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@router.post("/stream/stop")
def stop_stream():
    sm = get_state_machine()
    sm.viewer_disconnected()
    return {"status": "ok"}


@router.get("/snapshot")
def snapshot():
    camera = get_camera()
    camera.start()
    frame = camera.capture_frame()
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Content-Disposition": f'attachment; filename="catcam-{timestamp}.jpg"'},
    )
```

Remove those route handlers from `app.py`.

Expected: stream routes behave unchanged.

- [ ] **Step 5: Extract status, resources, cameras, and settings routes**

Create `backend/catcam/api/routes/status.py`:

```python
from __future__ import annotations

from fastapi import APIRouter

from catcam.state import get_state_machine

router = APIRouter()


@router.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": len(sm.get_recordings()),
        "health": sm.get_health(),
    }
```

Create `backend/catcam/api/routes/resources.py`:

```python
from __future__ import annotations

from fastapi import APIRouter

from catcam.state import get_state_machine

router = APIRouter()


@router.get("/resources/summary")
def get_resource_summary(hours: int = 24):
    sm = get_state_machine()
    return sm.get_resource_summary(hours=hours)


@router.get("/resources/daily-report")
def get_daily_resource_report(date: str | None = None):
    sm = get_state_machine()
    return sm.get_daily_resource_report(date=date)
```

Create `backend/catcam/api/routes/cameras.py`:

```python
from __future__ import annotations

from fastapi import APIRouter

from catcam.config.camera_registry import load_cameras, local_camera_fallback

router = APIRouter()


@router.get("/cameras")
def list_cameras():
    cameras = load_cameras()
    if cameras:
        return cameras
    return local_camera_fallback()
```

Create `backend/catcam/api/routes/settings.py`:

```python
from __future__ import annotations

from fastapi import APIRouter

from catcam.config.settings import get_settings

router = APIRouter()


@router.get("/settings")
def read_settings():
    return get_settings().to_dict()


@router.patch("/settings")
def update_settings(data: dict):
    return get_settings().update(data).to_dict()
```

Remove the matching route handlers from `app.py`.

Expected: these endpoint paths and response shapes are unchanged.

- [ ] **Step 6: Extract recording routes**

Create `backend/catcam/api/routes/recordings.py` by moving the recording handlers from `app.py`.

Use these imports:

```python
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

from catcam.recordings.storage import safe_recording_dir
from catcam.state import get_state_machine

router = APIRouter()
```

Use `safe_recording_dir(sm.recordings_dir, recording_id)` anywhere the old route used `_safe_recording_id(sm, recording_id)`.

Expected: recording listing, manual start, delete, video playback, thumbnails, detection JSON, and detection frame routes behave unchanged.

- [ ] **Step 7: Extract static frontend helpers**

Create `backend/catcam/api/static.py`:

```python
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


FRONTEND_DIST = Path(__file__).resolve().parents[4] / "frontend" / "dist"


def mount_static_frontend(app: FastAPI) -> None:
    if not FRONTEND_DIST.exists():
        return

    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{path:path}")
    def serve_frontend(path: str):
        candidate = FRONTEND_DIST / path
        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
```

Remove static mounting and catch-all route code from `app.py`, and call:

```python
mount_static_frontend(app)
```

after router registration.

Expected: built frontend serving stays unchanged.

- [ ] **Step 8: Rebuild `catcam/app.py` around routers**

After extraction, `backend/catcam/app.py` should contain:

```python
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from catcam.api.middleware import BasicAuthMiddleware
from catcam.api.routes import cameras, recordings, resources, settings, status, stream
from catcam.api.static import mount_static_frontend
from catcam.camera import get_camera
from catcam.config.camera_registry import check_camera_health
from catcam.monitoring.health import recent_error_handler
from catcam.recordings import repository
from catcam.state import get_state_machine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logging.getLogger("catcam.state").setLevel(logging.DEBUG)
logging.getLogger("catcam.camera").setLevel(logging.DEBUG)
logging.getLogger("picamera2").setLevel(logging.WARNING)
logging.getLogger("libcamera").setLevel(logging.WARNING)

root_logger = logging.getLogger()
if recent_error_handler not in root_logger.handlers:
    root_logger.addHandler(recent_error_handler)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_camera()
    get_state_machine()
    await check_camera_health()
    yield
    get_state_machine().stop()
    get_camera().stop()
    repository.close_db()


app = FastAPI(title="Cat Cam", lifespan=lifespan)

app.add_middleware(BasicAuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(stream.router)
app.include_router(status.router)
app.include_router(resources.router)
app.include_router(cameras.router)
app.include_router(recordings.router)
app.include_router(settings.router)

mount_static_frontend(app)
```

Expected: `catcam.app:app` imports without root modules.

- [ ] **Step 9: Update status app tests**

In `backend/tests/test_status_health.py`, replace:

```python
import main
```

with:

```python
from catcam import app as main
```

Update monkeypatch targets from root modules to package modules. For example:

```python
monkeypatch.setattr(main, "get_state_machine", lambda: fake_sm)
```

should become the route-module target that the endpoint actually imports:

```python
from catcam.api.routes import status
monkeypatch.setattr(status, "get_state_machine", lambda: fake_sm)
```

Expected: tests patch the module where the route looks up the dependency.

- [ ] **Step 10: Run app tests and import check**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v tests/test_status_health.py
uv run python -c "from catcam.app import app; print(app.title)"
```

Expected: status tests pass, and import check prints `Cat Cam`.

- [ ] **Step 11: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend/catcam backend/tests
git commit -m "refactor: split FastAPI app into routers"
```

Expected: commit succeeds.

---

### Task 6: Update Commands, Docs, And Entry Points

**Files:**
- Modify: `Makefile`
- Modify: `scripts/run.sh`
- Modify: `README.md`
- Modify: `backend/scripts/index_recordings.py`
- Modify: docs only where they describe the current command surface

- [ ] **Step 1: Update Makefile backend commands**

In `Makefile`, replace both backend uvicorn commands:

```make
uvicorn main:app
```

with:

```make
uvicorn catcam.app:app
```

Expected: `make dev` and `make dev-backend` start the package app.

- [ ] **Step 2: Update run script**

In `scripts/run.sh`, replace:

```bash
"$UV_BIN" run uvicorn main:app --host 0.0.0.0 --port 8000
```

with:

```bash
"$UV_BIN" run uvicorn catcam.app:app --host 0.0.0.0 --port 8000
```

Expected: service startup uses the package app.

- [ ] **Step 3: Update README command examples**

In `README.md`, replace:

```bash
uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

with:

```bash
uv run uvicorn catcam.app:app --host 0.0.0.0 --port 8000
```

Also update any prose that says backend modules live directly under `backend/` so it refers to `backend/catcam/`.

Expected: README reflects the supported entrypoint.

- [ ] **Step 4: Verify no root entrypoint references remain in current operational files**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
rg "uvicorn main:app|import main|from main import|import db|from camera import|from state import|from settings import|from detection import|from motion import|from health import|import resource_monitor" backend Makefile scripts README.md
```

Expected: no matches in active source, tests, scripts, Makefile, or README. Historical docs under `docs/` may still mention old paths and do not block this task.

- [ ] **Step 5: Run command import checks**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run python -c "from catcam.app import app; print(app.title)"
uv run python scripts/index_recordings.py --help
```

Expected: first command prints `Cat Cam`; second command prints script usage.

- [ ] **Step 6: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add Makefile scripts/run.sh README.md backend/scripts/index_recordings.py
git commit -m "chore: switch backend entrypoint to package app"
```

Expected: commit succeeds.

---

### Task 7: Add Boundary Tests And Remove Root Python Modules

**Files:**
- Create: `backend/tests/test_package_boundaries.py`
- Verify deleted root modules stay deleted

- [ ] **Step 1: Add package boundary tests**

Create `backend/tests/test_package_boundaries.py`:

```python
from pathlib import Path


def test_backend_root_has_no_application_python_modules():
    backend_root = Path(__file__).parent.parent
    root_python_files = sorted(path.name for path in backend_root.glob("*.py"))
    assert root_python_files == []


def test_public_config_exports_settings():
    from catcam.config.settings import Settings

    settings = Settings()
    assert settings.recording_duration > 0


def test_public_state_facade_exports_state_types():
    from catcam.state import CameraState

    assert CameraState.MONITORING.value == "monitoring"
```

Expected: the root clutter rule is captured by a test.

- [ ] **Step 2: Confirm root Python modules are gone**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
find backend -maxdepth 1 -name '*.py' -print
```

Expected: no output.

- [ ] **Step 3: Run boundary tests**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v tests/test_package_boundaries.py
```

Expected: all boundary tests pass.

- [ ] **Step 4: Commit**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend/tests/test_package_boundaries.py
git commit -m "test: assert backend package boundaries"
```

Expected: commit succeeds.

---

### Task 8: Full Verification

**Files:**
- Modify only if verification exposes a migration miss

- [ ] **Step 1: Run full backend tests**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run pytest -v
```

Expected: all backend tests pass.

- [ ] **Step 2: Run app import check**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/backend
uv run python -c "from catcam.app import app; print(app.title)"
```

Expected: prints `Cat Cam`.

- [ ] **Step 3: Verify operational references**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
rg "uvicorn main:app|from camera import|from state import|from settings import|from detection import|from motion import|from health import|import db|import main" backend Makefile scripts README.md
```

Expected: no matches.

- [ ] **Step 4: Verify root backend has no application Python files**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
find backend -maxdepth 1 -name '*.py' -print
```

Expected: no output.

- [ ] **Step 5: Run frontend build to catch docs-command drift only if dependencies are installed**

Run:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi/frontend
pnpm run build
```

Expected: production frontend build passes. If `node_modules` is missing, run `pnpm install` first only with user-approved network access or an existing local package store.

- [ ] **Step 6: Final commit for verification fixes if any were needed**

If Step 1 through Step 5 required fixes, commit them:

```bash
cd /Users/michaelnguyen/.codex/worktrees/455a/cam-pi
git add backend Makefile scripts README.md frontend
git commit -m "fix: complete backend package migration"
```

Expected: commit succeeds only if fixes were made. If no files changed, skip this commit.
