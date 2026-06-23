# Backend Reorganization Design

## Goal

Reorganize the Cat Cam backend into a proper Python package and split the largest root modules by responsibility. The refactor should improve code quality, make future backend work easier to reason about, and remove application modules from the `backend/` root.

Runtime behavior should remain unchanged. API routes, recording paths, settings files, database files, model locations, and deployment behavior should continue to work after command and import path updates.

## Non-Goals

- Do not change the public API response shapes.
- Do not change the recording directory layout or SQLite schema except where an existing migration path already handles it.
- Do not add a broad dependency injection framework, service container, or other ceremony that is not justified by the current app.
- Do not keep compatibility shim modules such as `backend/camera.py` or `backend/state.py`; the point of the refactor is to clear the backend root.

## Package Shape

Create a `catcam` package under `backend/`:

```text
backend/
  catcam/
    __init__.py
    app.py

    api/
      __init__.py
      middleware.py
      static.py
      routes/
        __init__.py
        cameras.py
        recordings.py
        resources.py
        settings.py
        status.py
        stream.py

    camera/
      __init__.py
      audio.py
      hardware.py
      outputs.py
      service.py

    config/
      __init__.py
      camera_registry.py
      settings.py

    monitoring/
      __init__.py
      detection.py
      health.py
      motion.py
      resource_repository.py
      resources.py

    recordings/
      __init__.py
      indexing.py
      repository.py
      storage.py

    state/
      __init__.py
      machine.py
      notifications.py
```

The `backend/` root remains for project and runtime files only, including `pyproject.toml`, `uv.lock`, `models/`, `tests/`, `scripts/`, generated `settings.json`, generated `recordings.db`, and generated `recordings/`.

## Entrypoint

Switch the FastAPI entrypoint from:

```bash
uvicorn main:app
```

to:

```bash
uvicorn catcam.app:app
```

Update `Makefile`, `scripts/run.sh`, README, service-related docs, scripts, and tests to use the new entrypoint. The package entrypoint is the supported path.

## API Layer

Move `backend/main.py` responsibilities into `catcam/app.py` and route modules.

`catcam/app.py` owns:

- FastAPI app creation
- lifespan startup and shutdown work
- CORS setup
- middleware registration
- router registration
- static frontend serving registration

Route modules own endpoint handlers:

- `api/routes/stream.py`: `/stream`, `/stream/stop`, `/snapshot`
- `api/routes/status.py`: `/status`
- `api/routes/resources.py`: `/resources/summary`, `/resources/daily-report`
- `api/routes/cameras.py`: `/cameras`
- `api/routes/recordings.py`: recording list, manual start, delete, video playback, thumbnails, detections, and detection frames
- `api/routes/settings.py`: `/settings` GET/PATCH

Supporting API modules:

- `api/middleware.py`: basic auth middleware
- `api/static.py`: built frontend static-file helpers and fallback behavior

Route modules should call stable package facades such as `catcam.state.get_state_machine()` and `catcam.camera.get_camera()` instead of importing deep implementation modules when possible.

## Camera Layer

Split `backend/camera.py` while preserving a simple public camera facade.

- `camera/service.py`: `Camera`, `get_camera()`, stream frame capture, MJPEG generation support, direct recording, and pre-roll recording orchestration.
- `camera/audio.py`: `AudioRingBuffer`, ALSA availability probing/cache, PCM trimming, and WAV writing helpers.
- `camera/outputs.py`: `AlsaFfmpegOutput`, FFmpeg output creation, and muxing PCM audio into MP4.
- `camera/hardware.py`: Picamera2-specific startup errors, unregistered encoder stop handling, sensor mode selection, and resolution selection.
- `camera/__init__.py`: exports `Camera`, `get_camera`, `CameraStartError`, and any other intentionally public camera API.

Keep Pi-specific imports contained in the camera package. Tests that fake Picamera2 should only need to patch this package boundary.

## Monitoring Layer

Move monitoring and diagnostics modules under `catcam/monitoring`.

- `motion.py`: existing frame-difference `MotionDetector`.
- `detection.py`: existing subject detector and detection dataclass.
- `health.py`: system and backend health snapshot helpers plus recent error log handler.
- `resources.py`: resource summary and daily report formatting.
- `resource_repository.py`: resource sample persistence helpers currently mixed into `db.py`.

This keeps report formatting separate from SQLite persistence while grouping both under the monitoring domain.

## Recording Layer

Split `backend/db.py` into recording persistence, indexing, and filesystem storage helpers.

- `recordings/repository.py`: database connection lifecycle, recording CRUD/listing, size updates, detection metadata updates, and detection metadata reads.
- `recordings/indexing.py`: rebuilding/indexing recording directories into SQLite.
- `recordings/storage.py`: safe recording ID/path handling, directory sizing, delete helpers, and disk cleanup support.

The recording database file should remain at `backend/recordings.db` unless explicitly configured otherwise. Existing recording IDs and directory layouts remain stable.

## Config Layer

- `config/settings.py`: existing settings dataclass, validation, JSON persistence, and `get_settings()`.
- `config/camera_registry.py`: camera registry loading from `backend/cameras.json` with the existing single-camera fallback.

Settings should continue to write local device configuration to `backend/settings.json`.

## State Layer

Split `backend/state.py` into orchestration and helpers.

- `state/machine.py`: `CameraState`, `CameraStateMachine`, viewer tracking, monitoring loop, motion-to-recording transition, recording orchestration, status generation, and health integration.
- `state/notifications.py`: ntfy payload building and send helpers.
- `state/__init__.py`: exports `CameraState`, `CameraStateMachine`, and `get_state_machine`.

The state machine should delegate filesystem cleanup, recording indexing, resource persistence, and notification sending to domain helpers. It should still remain the single coordinator for camera mode transitions.

## Migration Strategy

Implement as a behavior-preserving refactor:

1. Create the `catcam` package and move smaller modules first: settings, motion, detection, health, and resource summaries.
2. Split recording and resource persistence out of `db.py`.
3. Split `camera.py`, keeping `camera/service.py` and `camera/__init__.py` as the public camera boundary.
4. Split `state.py`, keeping `state/machine.py` and `state/__init__.py` as the public state boundary.
5. Split `main.py` into `app.py` and route modules.
6. Update imports, tests, scripts, README, and `Makefile` to use `catcam.app:app`.
7. Remove old root Python modules after tests pass.

Each step should keep the test suite runnable. Avoid broad behavior edits while moving code.

## Testing And Verification

Existing tests are the main safety net. Update import paths without rewriting test intent.

Verification commands:

```bash
cd backend && uv run pytest -v
cd backend && uv run python -c "from catcam.app import app; print(app.title)"
```

Add focused tests only where the new boundaries create value, such as checking that `catcam.camera` and `catcam.state` export the intended public facade.

## Success Criteria

- No application `.py` modules remain directly in `backend/` root.
- `make run`, `make run-no-build`, `make dev`, and `make test` use the new backend package entrypoint.
- `scripts/run.sh` starts `uvicorn catcam.app:app`.
- Existing backend tests pass.
- Existing API endpoints and storage locations continue to work.
- The largest modules are split into clear domain packages without adding unnecessary architectural ceremony.
