# Pre-roll Camera Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add 5-second video pre-roll to motion-triggered clips while keeping the current MJPEG live stream working.

**Architecture:** `Camera` becomes the owner of a long-lived monitoring pipeline with a Picamera2 circular H.264 buffer. `CameraStateMachine` samples motion frames from that running pipeline and records from the circular buffer when motion triggers, instead of stopping and restarting the camera around detection.

**Tech Stack:** Python 3.13, FastAPI, Picamera2 0.3.33, OpenCV, pytest, React 18, TypeScript, Vite.

---

## File Structure

- Modify `backend/settings.py`: add `pre_record_seconds` with validation and persistence.
- Create `backend/tests/test_settings.py`: cover settings serialization, update, and validation for pre-roll.
- Modify `backend/camera.py`: add circular pre-roll recording methods while preserving `record_video()` as fallback.
- Create `backend/tests/test_camera_preroll.py`: unit-test the new camera API with fake Picamera2 modules.
- Modify `backend/state.py`: keep the camera pipeline warm during monitoring/streaming, sample frames continuously, and call `record_with_preroll()`.
- Create `backend/tests/test_state_preroll.py`: unit-test state-machine calls without Pi hardware.
- Modify `frontend/src/components/SettingsModal.tsx`: expose a pre-record slider.
- Verify with backend pytest and frontend production build.

---

### Task 1: Add `pre_record_seconds` Setting

**Files:**
- Modify: `backend/settings.py`
- Create: `backend/tests/test_settings.py`

- [ ] **Step 1: Write failing settings tests**

Create `backend/tests/test_settings.py`:

```python
import json


def test_default_settings_include_five_second_preroll():
    from settings import Settings

    settings = Settings()

    assert settings.pre_record_seconds == 5
    assert settings.to_dict()["pre_record_seconds"] == 5


def test_update_accepts_valid_preroll_value(tmp_path, monkeypatch):
    import settings as settings_module
    from settings import Settings

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "SETTINGS_FILE", settings_file)
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 10})

    assert errors == {}
    assert settings.pre_record_seconds == 10
    assert json.loads(settings_file.read_text())["pre_record_seconds"] == 10


def test_update_rejects_invalid_preroll_value(tmp_path, monkeypatch):
    import settings as settings_module
    from settings import Settings

    monkeypatch.setattr(settings_module, "SETTINGS_FILE", tmp_path / "settings.json")
    settings = Settings()

    errors = settings.update({"pre_record_seconds": 16})

    assert errors == {"pre_record_seconds": "Must be between 0 and 15"}
    assert settings.pre_record_seconds == 5
```

- [ ] **Step 2: Run settings tests and confirm failure**

Run:

```bash
cd backend && pytest tests/test_settings.py -v
```

Expected: failure because `Settings` has no `pre_record_seconds`.

- [ ] **Step 3: Implement the setting**

In `backend/settings.py`, update `VALIDATION_RANGES`:

```python
VALIDATION_RANGES = {
    "motion_threshold": (1.0, 100.0),
    "motion_min_area": (0.1, 10.0),
    "recording_duration": (5, 120),
    "pre_record_seconds": (0, 15),
    "retention_days": (1, 365),
    "notification_cooldown": (30, 3600),
    "detection_confidence": (0.1, 1.0),
    "exposure_value": (-8.0, 8.0),
}
```

In the `Settings` dataclass, insert the new field after `recording_duration`:

```python
@dataclass
class Settings:
    motion_detection_enabled: bool = True
    motion_threshold: float = 25.0
    motion_min_area: float = 0.5
    recording_duration: int = 30
    pre_record_seconds: int = 5
    retention_days: int = 30
    notifications_enabled: bool = True
    ntfy_topic: str = ""
    notification_cooldown: int = 300
    detection_confidence: float = 0.5
    exposure_value: float = -1.5
```

- [ ] **Step 4: Run settings tests and confirm pass**

Run:

```bash
cd backend && pytest tests/test_settings.py -v
```

Expected: all three tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/settings.py backend/tests/test_settings.py
git commit -m "feat: add pre-record settings"
```

---

### Task 2: Add Camera Pre-roll API

**Files:**
- Modify: `backend/camera.py`
- Create: `backend/tests/test_camera_preroll.py`

- [ ] **Step 1: Write failing camera API tests**

Create `backend/tests/test_camera_preroll.py`:

```python
import importlib
import sys
import types


class FakeCircularOutput2:
    def __init__(self, buffer_duration_ms):
        self.buffer_duration_ms = buffer_duration_ms
        self.opened = []
        self.closed = 0

    def open_output(self, output):
        self.opened.append(output)

    def close_output(self):
        self.closed += 1


class FakePyavOutput:
    def __init__(self, filename):
        self.filename = filename


class FakeH264Encoder:
    pass


class FakePicamera2:
    def __init__(self):
        self.camera_properties = {"PixelArraySize": (2048, 1536), "Model": "fake"}
        self.sensor_modes = []
        self.started = 0
        self.stopped = 0
        self.start_encoder_calls = []
        self.stop_encoder_calls = 0

    def create_video_configuration(self, **kwargs):
        self.config = kwargs
        return kwargs

    def configure(self, config):
        self.configured = config

    def set_controls(self, controls):
        self.controls = controls

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def start_encoder(self, encoder, output):
        self.start_encoder_calls.append((encoder, output))

    def stop_encoder(self, encoder=None):
        self.stop_encoder_calls += 1

    def capture_file(self, buffer, format):
        buffer.write(b"jpeg")


def import_camera_with_fakes(monkeypatch):
    fake_picamera2 = types.ModuleType("picamera2")
    fake_picamera2.Picamera2 = FakePicamera2

    fake_encoders = types.ModuleType("picamera2.encoders")
    fake_encoders.H264Encoder = FakeH264Encoder

    fake_outputs = types.ModuleType("picamera2.outputs")
    fake_outputs.FfmpegOutput = object
    fake_outputs.CircularOutput2 = FakeCircularOutput2
    fake_outputs.PyavOutput = FakePyavOutput

    fake_prctl = types.ModuleType("prctl")
    fake_prctl.set_pdeathsig = lambda signal: None

    monkeypatch.setitem(sys.modules, "picamera2", fake_picamera2)
    monkeypatch.setitem(sys.modules, "picamera2.encoders", fake_encoders)
    monkeypatch.setitem(sys.modules, "picamera2.outputs", fake_outputs)
    monkeypatch.setitem(sys.modules, "prctl", fake_prctl)
    sys.modules.pop("camera", None)
    return importlib.import_module("camera")


def test_start_monitoring_pipeline_starts_camera_and_circular_buffer(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    assert camera.picam2.started == 1
    assert len(camera.picam2.start_encoder_calls) == 1
    output = camera.picam2.start_encoder_calls[0][1]
    assert output.buffer_duration_ms == 5000


def test_record_with_preroll_opens_and_closes_mp4_output(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    camera.record_with_preroll("recordings/event/video.mp4", duration=0, pre_roll_seconds=5)

    output = camera.picam2.start_encoder_calls[0][1]
    assert output.opened[0].filename == "recordings/event/video.mp4"
    assert output.closed == 1
    assert camera.picam2.stop_encoder_calls == 0


def test_zero_preroll_uses_existing_record_video(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    calls = []
    monkeypatch.setattr(camera, "record_video", lambda filepath, duration: calls.append((filepath, duration)))

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=0)

    assert calls == [("recordings/event/video.mp4", 12)]
```

- [ ] **Step 2: Run camera tests and confirm failure**

Run:

```bash
cd backend && pytest tests/test_camera_preroll.py -v
```

Expected: failure because `Camera` has no pre-roll methods.

- [ ] **Step 3: Implement imports and instance fields**

In `backend/camera.py`, change the Picamera2 output import to:

```python
from picamera2.outputs import CircularOutput2, FfmpegOutput, PyavOutput
```

In `Camera.__init__`, after `self._running = False`, add:

```python
        self._monitoring_encoder: H264Encoder | None = None
        self._monitoring_output: CircularOutput2 | None = None
        self._monitoring_pre_roll_seconds = 0
```

- [ ] **Step 4: Add monitoring pipeline methods**

In `backend/camera.py`, add these methods to `Camera` above `record_video()`:

```python
    def start_monitoring_pipeline(self, pre_roll_seconds: int = 5):
        """Keep the camera running and maintain a circular encoded pre-roll buffer."""
        pre_roll_seconds = max(0, int(pre_roll_seconds))
        with self._lock:
            if not self._running:
                self.picam2.start()
                self._running = True

            if pre_roll_seconds <= 0:
                return

            if (
                self._monitoring_encoder is not None
                and self._monitoring_output is not None
                and self._monitoring_pre_roll_seconds == pre_roll_seconds
            ):
                return

            if self._monitoring_encoder is not None:
                self.picam2.stop_encoder(self._monitoring_encoder)

            self._monitoring_encoder = H264Encoder()
            self._monitoring_output = CircularOutput2(
                buffer_duration_ms=pre_roll_seconds * 1000
            )
            self.picam2.start_encoder(
                self._monitoring_encoder,
                self._monitoring_output,
            )
            self._monitoring_pre_roll_seconds = pre_roll_seconds

    def stop_monitoring_pipeline(self, stop_camera: bool = True):
        """Stop circular pre-roll resources, and optionally stop the camera."""
        with self._lock:
            if self._monitoring_encoder is not None:
                self.picam2.stop_encoder(self._monitoring_encoder)
                self._monitoring_encoder = None
                self._monitoring_output = None
                self._monitoring_pre_roll_seconds = 0

            if stop_camera and self._running:
                self.picam2.stop()
                self._running = False

    def capture_detection_frame(self) -> bytes:
        """Capture a JPEG frame from the running camera for motion detection."""
        self.start()
        return self.capture_frame()

    def record_with_preroll(
        self,
        filepath: str,
        duration: float,
        pre_roll_seconds: int = 5,
    ):
        """Record an MP4 containing circular pre-roll plus the post-trigger duration."""
        if pre_roll_seconds <= 0:
            self.record_video(filepath, duration)
            return

        self.start_monitoring_pipeline(pre_roll_seconds)
        with self._lock:
            output = self._monitoring_output

        if output is None:
            logger.warning("Pre-roll output unavailable; falling back to normal recording")
            self.record_video(filepath, duration)
            return

        try:
            output.open_output(PyavOutput(filepath))
            time.sleep(duration)
        except Exception:
            logger.exception("Pre-roll recording failed; falling back to normal recording")
            self.stop_monitoring_pipeline(stop_camera=False)
            self.record_video(filepath, duration)
        finally:
            try:
                output.close_output()
            except Exception:
                logger.exception("Failed to close pre-roll output for %s", filepath)
```

- [ ] **Step 5: Run camera tests and confirm pass**

Run:

```bash
cd backend && pytest tests/test_camera_preroll.py -v
```

Expected: all tests pass.

- [ ] **Step 6: Commit**

```bash
git add backend/camera.py backend/tests/test_camera_preroll.py
git commit -m "feat: add camera pre-roll recording API"
```

---

### Task 3: Integrate Pre-roll Into the State Machine

**Files:**
- Modify: `backend/state.py`
- Create: `backend/tests/test_state_preroll.py`

- [ ] **Step 1: Write failing state-machine tests**

Create `backend/tests/test_state_preroll.py`:

```python
from pathlib import Path


class FakeCamera:
    def __init__(self):
        self.started_pipelines = []
        self.stopped_pipelines = []
        self.frames = [b"a", b"b"]
        self.recordings = []
        self.stop_calls = 0

    def start_monitoring_pipeline(self, pre_roll_seconds):
        self.started_pipelines.append(pre_roll_seconds)

    def stop_monitoring_pipeline(self, stop_camera=True):
        self.stopped_pipelines.append(stop_camera)

    def capture_detection_frame(self):
        return self.frames.pop(0) if self.frames else b"b"

    def record_with_preroll(self, filepath, duration, pre_roll_seconds):
        self.recordings.append((Path(filepath).name, duration, pre_roll_seconds))
        Path(filepath).write_bytes(b"video")

    def stop(self):
        self.stop_calls += 1


class FakeSettings:
    motion_detection_enabled = True
    motion_threshold = 25.0
    motion_min_area = 0.5
    recording_duration = 30
    pre_record_seconds = 5
    notifications_enabled = False
    ntfy_topic = ""
    notification_cooldown = 300
    retention_days = 30


def test_monitoring_motion_check_uses_running_pipeline(tmp_path, monkeypatch):
    import state

    camera = FakeCamera()
    settings = FakeSettings()
    sm = state.CameraStateMachine(recordings_dir=str(tmp_path))
    sm._motion_detector.detect = lambda frame_a, frame_b, threshold, min_area: True

    previous, triggered, thumbnail = sm._check_motion(camera, settings, previous_frame=None)
    previous, triggered, thumbnail = sm._check_motion(camera, settings, previous_frame=previous)

    assert camera.started_pipelines == [5, 5]
    assert camera.stop_calls == 0
    assert triggered is True
    assert thumbnail == b"b"


def test_record_uses_preroll_api(tmp_path, monkeypatch):
    import state

    camera = FakeCamera()
    monkeypatch.setattr(state, "get_camera", lambda: camera)
    monkeypatch.setattr(state, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(state.CameraStateMachine, "_free_disk_space", lambda self: None)
    monkeypatch.setattr(state.CameraStateMachine, "_analyze_recording", lambda self, rec_dir: None)

    sm = state.CameraStateMachine(recordings_dir=str(tmp_path))
    sm._record(thumbnail_frame=b"thumb")

    assert camera.recordings == [("video.mp4", 30, 5)]
    assert camera.stop_calls == 0
```

- [ ] **Step 2: Run state pre-roll tests and confirm failure**

Run:

```bash
cd backend && pytest tests/test_state_preroll.py -v
```

Expected: failure because `_check_motion()` and `record_with_preroll()` integration do not exist.

- [ ] **Step 3: Add a motion-check helper**

In `backend/state.py`, add this method to `CameraStateMachine` above `_monitor_loop()`:

```python
    def _check_motion(self, camera, settings, previous_frame: bytes | None):
        """Sample one frame from the running camera pipeline and detect motion."""
        camera.start_monitoring_pipeline(settings.pre_record_seconds)
        current_frame = camera.capture_detection_frame()

        if previous_frame is None:
            return current_frame, False, None

        detected = self._motion_detector.detect(
            previous_frame,
            current_frame,
            settings.motion_threshold,
            settings.motion_min_area,
        )
        return current_frame, detected, current_frame if detected else None
```

- [ ] **Step 4: Update monitoring loop to avoid camera stop gaps**

In `backend/state.py`, update `_monitor_loop()` so it initializes `previous_motion_frame` before the loop and uses `_check_motion()` for both `MONITORING` and `STREAMING`:

```python
    def _monitor_loop(self):
        camera = get_camera()
        previous_motion_frame: bytes | None = None
        # Initialise cpu_percent tracking
        psutil.Process().cpu_percent(interval=None)

        while self._running:
            self._log_system_stats()

            with self._lock:
                current_state = self._state
                viewer_count = self._viewer_count
                now = time.time()
                time_since_viewer = now - self._last_viewer_time
                time_since_heartbeat = now - self._last_viewer_heartbeat

            settings = get_settings()

            if not settings.motion_detection_enabled:
                previous_motion_frame = None
                camera.stop_monitoring_pipeline(stop_camera=viewer_count == 0)
                time.sleep(2)
                continue

            if current_state == CameraState.STREAMING:
                if viewer_count == 0 and time_since_viewer >= self.presence_timeout:
                    with self._lock:
                        self._set_state(CameraState.MONITORING)
                elif viewer_count > 0 and time_since_heartbeat >= self.streaming_timeout:
                    logger.warning(
                        "No viewer heartbeat for %.0fs, resetting %d stale viewer(s)",
                        time_since_heartbeat,
                        viewer_count,
                    )
                    with self._lock:
                        self._viewer_count = 0
                        self._set_state(CameraState.MONITORING)

            if current_state in (CameraState.MONITORING, CameraState.STREAMING):
                previous_motion_frame, detected, thumbnail = self._check_motion(
                    camera,
                    settings,
                    previous_motion_frame,
                )
                if detected:
                    with self._lock:
                        self._set_state(CameraState.RECORDING)
                    logger.info("Motion detected, starting pre-roll recording")
                    self._record(thumbnail_frame=thumbnail)
                    previous_motion_frame = None
                else:
                    time.sleep(1)

            elif current_state == CameraState.RECORDING:
                time.sleep(0.1)
```

- [ ] **Step 5: Update `_record()` to use the pre-roll API**

In `backend/state.py`, replace the camera start/record/stop block in `_record()`:

```python
        camera = get_camera()
        camera.start()
        camera.record_video(str(filepath), get_settings().recording_duration)
        camera.stop()
```

with:

```python
        settings = get_settings()
        camera = get_camera()
        camera.record_with_preroll(
            str(filepath),
            settings.recording_duration,
            settings.pre_record_seconds,
        )
```

- [ ] **Step 6: Run state pre-roll tests and existing state tests**

Run:

```bash
cd backend && pytest tests/test_state_preroll.py tests/test_state_storage.py -v
```

Expected: all tests pass.

- [ ] **Step 7: Commit**

```bash
git add backend/state.py backend/tests/test_state_preroll.py
git commit -m "feat: record motion clips with pre-roll"
```

---

### Task 4: Expose Pre-record Setting in the Frontend

**Files:**
- Modify: `frontend/src/components/SettingsModal.tsx`

- [ ] **Step 1: Update frontend settings type**

In `frontend/src/components/SettingsModal.tsx`, add `pre_record_seconds` after `recording_duration`:

```ts
interface BackendSettings {
  motion_detection_enabled: boolean;
  motion_threshold: number;
  motion_min_area: number;
  recording_duration: number;
  pre_record_seconds: number;
  retention_days: number;
  notifications_enabled: boolean;
  ntfy_topic: string;
  notification_cooldown: number;
  exposure_value: number;
}
```

- [ ] **Step 2: Add the Recording slider**

In the `Recording` settings section, insert this block after the recording duration range:

```tsx
                <div className="settings-range">
                  <span>
                    <span>Pre-record (seconds)</span>
                    <span>{settings.pre_record_seconds}</span>
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={15}
                    step={1}
                    value={settings.pre_record_seconds}
                    onChange={(e) => update("pre_record_seconds", parseInt(e.target.value))}
                  />
                </div>
```

- [ ] **Step 3: Run frontend build**

Run:

```bash
cd frontend && npm run build
```

Expected: TypeScript compiles and Vite writes `dist/`.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/components/SettingsModal.tsx
git commit -m "feat: expose pre-record setting"
```

---

### Task 5: Full Verification and Pi Smoke Test Notes

**Files:**
- Modify: `docs/superpowers/plans/2026-06-09-preroll-camera-pipeline.md` only if verification notes need correction.

- [ ] **Step 1: Run all backend tests**

Run:

```bash
cd backend && pytest -v
```

Expected: all tests pass.

- [ ] **Step 2: Run frontend production build**

Run:

```bash
cd frontend && npm run build
```

Expected: build succeeds.

- [ ] **Step 3: Inspect final diff**

Run:

```bash
git status --short
git log --oneline -5
```

Expected: working tree is clean after commits; recent commits include settings, camera API, state integration, and frontend setting.

- [ ] **Step 4: Manual Pi verification**

On the Raspberry Pi:

```bash
./run.sh
```

Expected:

- Backend starts without Picamera2 import or circular-output errors.
- `/settings` includes `"pre_record_seconds": 5`.
- Live MJPEG stream opens before any motion event.
- A motion event produces a playable `recordings/{timestamp}/video.mp4`.
- The saved clip visibly includes about 5 seconds before the trigger moment.
- Opening live stream during monitoring does not stop detection or pre-roll recording.

- [ ] **Step 5: Final commit if verification updates were made**

If Task 5 changed this plan or follow-up docs, run:

```bash
git add docs/superpowers/plans/2026-06-09-preroll-camera-pipeline.md
git commit -m "docs: record pre-roll verification notes"
```
