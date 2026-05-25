# Subject Detection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add post-recording subject detection (person + cat) using MobileNet-SSD via OpenCV DNN, storing results as sidecar JSON and surfacing them as recording badges, a subject filter, and a detections panel in the video modal.

**Architecture:** A new `SubjectDetector` module wraps MobileNet-SSD via the already-installed `cv2.dnn` API. After each recording, a daemon thread scans 10 evenly-spaced frames and writes a `detections.json` sidecar. Recordings are reorganised from flat files into per-recording subdirectories (auto-migrated on startup). New API endpoints serve detection metadata and annotated frame images. The frontend adds subject badges and filter toggles to the recording list, and a detection frame strip to the video modal.

**Tech Stack:** Python 3.13 · OpenCV DNN (already installed via `opencv-python-headless`) · MobileNet-SSD Caffe model (~23 MB, VOC-trained) · React 18 · TypeScript · FastAPI

**Spec:** `docs/superpowers/specs/2026-05-25-subject-detection-design.md`

---

## File Map

**Created:**
- `backend/detection.py` — `Detection` dataclass, `SubjectDetector` class, `get_detector()` singleton
- `backend/models/.gitkeep` — keeps the models directory tracked by git
- `scripts/download_models.sh` — downloads MobileNet-SSD prototxt + caffemodel
- `backend/requirements-dev.txt` — pytest
- `backend/tests/__init__.py` — marks tests as a package
- `backend/tests/test_detection.py` — unit tests: `Detection` dataclass, `SubjectDetector` error handling
- `backend/tests/test_state_storage.py` — unit tests: migration, `get_recordings` subdirectory layout

**Modified:**
- `backend/settings.py` — add `detection_confidence: float = 0.5`
- `backend/state.py` — add `_migrate_recordings`, `_analyze_recording`; update `get_recordings`, `_free_disk_space`, `_record`; add imports for `json`, `cv2`, `get_detector`
- `backend/main.py` — update delete/video/thumbnail endpoints for subdirectory layout; add `GET /recordings/{id}/detections` and `GET /recordings/{id}/frames/{filename}`; add `import shutil`
- `frontend/src/types.ts` — extend `Recording` with `has_human`, `has_cat`, `analyzed`; add `DetectionResult` types
- `frontend/src/components/RecordingList.tsx` — subject filter bar, detection badges on recording items
- `frontend/src/App.tsx` — fetch detections on modal open; render detections panel alongside video player

---

### Task 1: Model files setup

**Files:**
- Create: `backend/models/.gitkeep`
- Create: `scripts/download_models.sh`
- Modify: `.gitignore`

- [ ] **Step 1: Create models directory**

```bash
mkdir -p /home/michael/dev/pi-monitor-cam/backend/models
touch /home/michael/dev/pi-monitor-cam/backend/models/.gitkeep
```

- [ ] **Step 2: Add model files to .gitignore**

Append to `/home/michael/dev/pi-monitor-cam/.gitignore`:

```
# MobileNet-SSD model files (downloaded separately via scripts/download_models.sh)
backend/models/*.prototxt
backend/models/*.caffemodel
```

- [ ] **Step 3: Create download script**

Create `/home/michael/dev/pi-monitor-cam/scripts/download_models.sh`:

```bash
#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS_DIR="$SCRIPT_DIR/../backend/models"
mkdir -p "$MODELS_DIR"

PROTOTXT="$MODELS_DIR/MobileNetSSD_deploy.prototxt"
CAFFEMODEL="$MODELS_DIR/MobileNetSSD_deploy.caffemodel"

if [ ! -f "$PROTOTXT" ]; then
    echo "Downloading MobileNetSSD_deploy.prototxt..."
    curl -fsSL \
        "https://raw.githubusercontent.com/chuanqi305/MobileNet-SSD/master/MobileNetSSD_deploy.prototxt" \
        -o "$PROTOTXT"
    echo "  done ($(wc -c < "$PROTOTXT") bytes)"
fi

if [ ! -f "$CAFFEMODEL" ]; then
    echo "Downloading MobileNetSSD_deploy.caffemodel (~23 MB)..."
    # VOC-trained model from chuanqi305/MobileNet-SSD (includes person=15, cat=8)
    curl -fsSL \
        "https://drive.google.com/uc?export=download&id=0B3gersZ2cHIxRm5PMWRoTkdHdHc" \
        -o "$CAFFEMODEL"
    FILESIZE=$(wc -c < "$CAFFEMODEL")
    if [ "$FILESIZE" -lt 10000000 ]; then
        rm "$CAFFEMODEL"
        echo "  ERROR: Download failed (got ${FILESIZE} bytes, expected ~23 MB)."
        echo "  Download manually: https://github.com/chuanqi305/MobileNet-SSD"
        exit 1
    fi
    echo "  done (${FILESIZE} bytes)"
fi

echo "Models are ready in $MODELS_DIR"
```

- [ ] **Step 4: Make script executable and commit**

```bash
chmod +x /home/michael/dev/pi-monitor-cam/scripts/download_models.sh
cd /home/michael/dev/pi-monitor-cam
git add backend/models/.gitkeep scripts/download_models.sh .gitignore
git commit -m "feat: add model download script and models directory"
```

Expected: commit succeeds.

---

### Task 2: SubjectDetector module

**Files:**
- Create: `backend/requirements-dev.txt`
- Create: `backend/tests/__init__.py`
- Create: `backend/tests/test_detection.py`
- Create: `backend/detection.py`

- [ ] **Step 1: Create dev requirements and install pytest**

Create `/home/michael/dev/pi-monitor-cam/backend/requirements-dev.txt`:

```
pytest==8.3.5
```

Install it:

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Expected: `Successfully installed pytest-8.3.5` (version may vary).

- [ ] **Step 2: Create tests package with conftest**

```bash
mkdir -p /home/michael/dev/pi-monitor-cam/backend/tests
touch /home/michael/dev/pi-monitor-cam/backend/tests/__init__.py
```

Create `/home/michael/dev/pi-monitor-cam/backend/tests/conftest.py`:

```python
import sys
from pathlib import Path

# Ensure backend/ modules (detection, state, settings, etc.) are importable
sys.path.insert(0, str(Path(__file__).parent.parent))
```

- [ ] **Step 3: Write failing tests**

Create `/home/michael/dev/pi-monitor-cam/backend/tests/test_detection.py`:

```python
import pytest


def test_detection_dataclass_fields():
    """Detection holds class_name, confidence, and fractional box coords."""
    from detection import Detection
    d = Detection(class_name="person", confidence=0.87, x=0.1, y=0.2, w=0.3, h=0.4)
    assert d.class_name == "person"
    assert d.confidence == pytest.approx(0.87)
    assert d.x == pytest.approx(0.1)
    assert d.y == pytest.approx(0.2)
    assert d.w == pytest.approx(0.3)
    assert d.h == pytest.approx(0.4)


def test_subject_detector_raises_when_models_missing(tmp_path, monkeypatch):
    """SubjectDetector raises FileNotFoundError when model files are absent."""
    import detection
    monkeypatch.setattr(detection, "MODELS_DIR", tmp_path)
    from detection import SubjectDetector
    with pytest.raises(FileNotFoundError, match="MobileNet-SSD model files not found"):
        SubjectDetector()
```

- [ ] **Step 4: Run tests — expect failure (module not yet created)**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -m pytest tests/test_detection.py -v
```

Expected: `ModuleNotFoundError: No module named 'detection'`

- [ ] **Step 5: Implement backend/detection.py**

Create `/home/michael/dev/pi-monitor-cam/backend/detection.py`:

```python
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# MobileNet-SSD VOC class labels — index matches model output class IDs
_CLASSES = [
    "background", "aeroplane", "bicycle", "bird", "boat",
    "bottle", "bus", "car", "cat", "chair", "cow",
    "diningtable", "dog", "horse", "motorbike", "person",
    "pottedplant", "sheep", "sofa", "train", "tvmonitor",
]

SUBJECT_CLASSES = {"person", "cat"}

MODELS_DIR = Path(__file__).parent / "models"


@dataclass
class Detection:
    class_name: str
    confidence: float
    # Bounding box as fractions of the image's width/height (0.0–1.0)
    x: float
    y: float
    w: float
    h: float


class SubjectDetector:
    def __init__(self, confidence_threshold: float = 0.5):
        prototxt = MODELS_DIR / "MobileNetSSD_deploy.prototxt"
        caffemodel = MODELS_DIR / "MobileNetSSD_deploy.caffemodel"
        if not prototxt.exists() or not caffemodel.exists():
            raise FileNotFoundError(
                f"MobileNet-SSD model files not found in {MODELS_DIR}. "
                "Run scripts/download_models.sh to download them."
            )
        self.net = cv2.dnn.readNetFromCaffe(str(prototxt), str(caffemodel))
        self.confidence_threshold = confidence_threshold
        logger.info("SubjectDetector loaded (threshold=%.2f)", confidence_threshold)

    def detect(self, frame: bytes) -> list[Detection]:
        """Detect persons and cats in a JPEG frame. Returns empty list if none found."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return []

        blob = cv2.dnn.blobFromImage(img, 0.007843, (300, 300), 127.5)
        self.net.setInput(blob)
        raw = self.net.forward()  # shape (1, 1, N, 7)

        results: list[Detection] = []
        for det in raw[0, 0]:
            confidence = float(det[2])
            if confidence < self.confidence_threshold:
                continue
            class_idx = int(det[1])
            if class_idx >= len(_CLASSES):
                continue
            class_name = _CLASSES[class_idx]
            if class_name not in SUBJECT_CLASSES:
                continue

            x1 = max(0.0, float(det[3]))
            y1 = max(0.0, float(det[4]))
            x2 = min(1.0, float(det[5]))
            y2 = min(1.0, float(det[6]))
            results.append(Detection(
                class_name=class_name,
                confidence=confidence,
                x=x1,
                y=y1,
                w=x2 - x1,
                h=y2 - y1,
            ))
        return results

    def annotate(self, frame: bytes, detections: list[Detection]) -> bytes:
        """Draw bounding boxes with labels on a JPEG frame. Returns annotated JPEG bytes."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return frame

        ih, iw = img.shape[:2]
        for det in detections:
            x1 = int(det.x * iw)
            y1 = int(det.y * ih)
            x2 = int((det.x + det.w) * iw)
            y2 = int((det.y + det.h) * ih)
            label = f"{det.class_name} {det.confidence:.0%}"
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.putText(
                img, label, (x1, max(y1 - 6, 12)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1,
            )

        success, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return bytes(buf) if success else frame


_detector: SubjectDetector | None = None


def get_detector() -> SubjectDetector:
    """Return the global SubjectDetector singleton. Creates it on first call.

    Raises FileNotFoundError if model files are not present.
    """
    global _detector
    if _detector is None:
        from settings import get_settings
        _detector = SubjectDetector(
            confidence_threshold=get_settings().detection_confidence
        )
    return _detector
```

- [ ] **Step 6: Run tests — expect both to pass**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -m pytest tests/test_detection.py -v
```

Expected:
```
tests/test_detection.py::test_detection_dataclass_fields PASSED
tests/test_detection.py::test_subject_detector_raises_when_models_missing PASSED
2 passed in ...
```

- [ ] **Step 7: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add backend/detection.py backend/requirements-dev.txt backend/tests/
git commit -m "feat: add SubjectDetector module (MobileNet-SSD, person + cat)"
```

---

### Task 3: Add detection_confidence setting

**Files:**
- Modify: `backend/settings.py`

- [ ] **Step 1: Add validation range**

In `backend/settings.py`, add `"detection_confidence": (0.1, 1.0)` to `VALIDATION_RANGES`:

```python
VALIDATION_RANGES = {
    "motion_threshold": (1.0, 100.0),
    "motion_min_area": (0.1, 10.0),
    "recording_duration": (5, 120),
    "retention_days": (1, 365),
    "notification_cooldown": (30, 3600),
    "detection_confidence": (0.1, 1.0),
}
```

- [ ] **Step 2: Add field to Settings dataclass**

Add `detection_confidence: float = 0.5` to the `Settings` dataclass, after `notification_cooldown`:

```python
@dataclass
class Settings:
    motion_detection_enabled: bool = True
    motion_threshold: float = 25.0
    motion_min_area: float = 0.5
    recording_duration: int = 30
    retention_days: int = 30
    notifications_enabled: bool = True
    ntfy_topic: str = ""
    notification_cooldown: int = 300
    detection_confidence: float = 0.5
```

- [ ] **Step 3: Verify settings load**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -c "from settings import get_settings; s = get_settings(); print(s.detection_confidence)"
```

Expected: `0.5`

- [ ] **Step 4: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add backend/settings.py
git commit -m "feat: add detection_confidence setting (default 0.5)"
```

---

### Task 4: Recording storage refactor + migration

**Files:**
- Create: `backend/tests/test_state_storage.py`
- Modify: `backend/state.py`

- [ ] **Step 1: Write failing storage tests**

Create `/home/michael/dev/pi-monitor-cam/backend/tests/test_state_storage.py`:

```python
import json
from pathlib import Path
import pytest


def test_migrate_flat_recordings(tmp_path):
    """Flat .mp4 + .jpg pairs are moved into timestamp subdirectories."""
    (tmp_path / "2026-05-25_10-30-00.mp4").write_bytes(b"fake video")
    (tmp_path / "2026-05-25_10-30-00.jpg").write_bytes(b"fake thumb")
    (tmp_path / "2026-05-25_11-00-00.mp4").write_bytes(b"fake video 2")

    from state import CameraStateMachine
    CameraStateMachine(recordings_dir=str(tmp_path))

    assert (tmp_path / "2026-05-25_10-30-00" / "video.mp4").exists()
    assert (tmp_path / "2026-05-25_10-30-00" / "thumbnail.jpg").exists()
    assert (tmp_path / "2026-05-25_11-00-00" / "video.mp4").exists()
    assert not (tmp_path / "2026-05-25_11-00-00" / "thumbnail.jpg").exists()
    assert not (tmp_path / "2026-05-25_10-30-00.mp4").exists()
    assert not (tmp_path / "2026-05-25_10-30-00.jpg").exists()


def test_migrate_idempotent(tmp_path):
    """Migration skips recordings already in subdirectory layout."""
    rec_dir = tmp_path / "2026-05-25_10-30-00"
    rec_dir.mkdir()
    (rec_dir / "video.mp4").write_bytes(b"fake video")

    from state import CameraStateMachine
    CameraStateMachine(recordings_dir=str(tmp_path))

    assert (rec_dir / "video.mp4").exists()


def test_get_recordings_lists_subdirectory_items(tmp_path):
    """get_recordings returns entries from subdirectory layout."""
    rec_dir = tmp_path / "2026-05-25_10-30-00"
    rec_dir.mkdir()
    (rec_dir / "video.mp4").write_bytes(b"x" * 2048)
    (rec_dir / "thumbnail.jpg").write_bytes(b"thumb")

    from state import CameraStateMachine
    sm = CameraStateMachine(recordings_dir=str(tmp_path))
    recs = sm.get_recordings()

    assert len(recs) == 1
    assert recs[0]["id"] == "2026-05-25_10-30-00"
    assert recs[0]["has_thumbnail"] is True
    assert recs[0]["analyzed"] is False
    assert recs[0]["has_human"] is False
    assert recs[0]["has_cat"] is False


def test_get_recordings_reads_detections_json(tmp_path):
    """get_recordings populates has_human/has_cat from detections.json when present."""
    rec_dir = tmp_path / "2026-05-25_10-30-00"
    rec_dir.mkdir()
    (rec_dir / "video.mp4").write_bytes(b"x")
    (rec_dir / "detections.json").write_text(json.dumps({
        "has_human": True,
        "has_cat": False,
        "analyzed_at": "2026-05-25T10:31:00",
        "frames": [],
    }))

    from state import CameraStateMachine
    sm = CameraStateMachine(recordings_dir=str(tmp_path))
    recs = sm.get_recordings()

    assert recs[0]["has_human"] is True
    assert recs[0]["has_cat"] is False
    assert recs[0]["analyzed"] is True
```

- [ ] **Step 2: Run tests — expect failures**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -m pytest tests/test_state_storage.py -v
```

Expected: 4 test failures — `CameraStateMachine` does not yet have migration or the new `get_recordings` shape.

- [ ] **Step 3: Update imports in state.py**

Replace the import block at the top of `backend/state.py` with:

```python
import json
import logging
import shutil
import threading
import time
import urllib.request
from datetime import datetime
from enum import Enum
from pathlib import Path

import cv2
import psutil

from camera import get_camera
from detection import get_detector
from motion import MotionDetector
from settings import get_settings
```

- [ ] **Step 4: Add _migrate_recordings method**

Add this method to `CameraStateMachine`, between `__init__` and `state` property:

```python
def _migrate_recordings(self):
    """Move flat {stem}.mp4 + {stem}.jpg files into {stem}/video.mp4 + {stem}/thumbnail.jpg."""
    for mp4 in list(self.recordings_dir.glob("*.mp4")):
        stem = mp4.stem
        target_dir = self.recordings_dir / stem
        if target_dir.exists() and (target_dir / "video.mp4").exists():
            # Already fully migrated — clean up any stale flat files
            mp4.unlink(missing_ok=True)
            mp4.with_suffix(".jpg").unlink(missing_ok=True)
            continue
        if not target_dir.exists():
            target_dir.mkdir()
        mp4.rename(target_dir / "video.mp4")
        jpg = mp4.with_suffix(".jpg")
        if jpg.exists():
            jpg.rename(target_dir / "thumbnail.jpg")
        logger.info("Migrated recording %s to subdirectory layout", stem)
```

- [ ] **Step 5: Call _migrate_recordings from __init__**

In `__init__`, add the call right after `self.recordings_dir.mkdir(exist_ok=True)`:

```python
self.recordings_dir = Path(recordings_dir)
self.recordings_dir.mkdir(exist_ok=True)
self._migrate_recordings()
```

- [ ] **Step 6: Replace get_recordings with subdirectory-aware version**

Replace the entire `get_recordings` method:

```python
def get_recordings(self, limit: int = 0, before: str | None = None, after: str | None = None) -> list[dict]:
    recordings = []
    for rec_dir in sorted(
        (d for d in self.recordings_dir.iterdir() if d.is_dir() and (d / "video.mp4").exists()),
        reverse=True,
    ):
        try:
            dt = datetime.strptime(rec_dir.name, "%Y-%m-%d_%H-%M-%S")
            timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            timestamp = rec_dir.name

        size = sum(f.stat().st_size for f in rec_dir.rglob("*") if f.is_file())

        has_human = False
        has_cat = False
        analyzed = False
        det_path = rec_dir / "detections.json"
        if det_path.exists():
            try:
                det_data = json.loads(det_path.read_text())
                has_human = bool(det_data.get("has_human", False))
                has_cat = bool(det_data.get("has_cat", False))
                analyzed = True
            except Exception:
                pass

        recordings.append({
            "id": rec_dir.name,
            "filename": "video.mp4",
            "timestamp": timestamp,
            "size": size,
            "has_thumbnail": (rec_dir / "thumbnail.jpg").exists(),
            "has_human": has_human,
            "has_cat": has_cat,
            "analyzed": analyzed,
        })

    if after:
        recordings = [r for r in recordings if r["timestamp"] > after]
    if before:
        recordings = [r for r in recordings if r["timestamp"] < before]
    if limit > 0:
        return recordings[: limit + 1]
    return recordings
```

- [ ] **Step 7: Replace _free_disk_space with subdirectory-aware version**

Replace the entire `_free_disk_space` method:

```python
def _free_disk_space(self, min_bytes: int = 1_073_741_824):
    """Delete oldest recordings if free disk space is below 1 GB,
    and delete recordings older than retention_days."""
    rec_dirs = sorted(
        d for d in self.recordings_dir.iterdir()
        if d.is_dir() and (d / "video.mp4").exists()
    )

    settings = get_settings()
    if settings.retention_days > 0:
        now = datetime.now()
        for rec_dir in list(rec_dirs):
            try:
                dt = datetime.strptime(rec_dir.name, "%Y-%m-%d_%H-%M-%S")
                if (now - dt).days > settings.retention_days:
                    logger.info(
                        "Retention: deleting %s (older than %d days)",
                        rec_dir.name, settings.retention_days,
                    )
                    shutil.rmtree(rec_dir)
                    rec_dirs.remove(rec_dir)
            except ValueError:
                continue

    while rec_dirs:
        free = shutil.disk_usage(self.recordings_dir).free
        if free >= min_bytes:
            break
        oldest = rec_dirs.pop(0)
        logger.warning(
            "Low disk space (%d MB free), deleting %s",
            free // 1_048_576, oldest.name,
        )
        shutil.rmtree(oldest)
```

- [ ] **Step 8: Update _record to use subdirectory layout**

Replace the entire `_record` method:

```python
def _record(self, thumbnail_frame: bytes | None = None):
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    rec_dir = self.recordings_dir / timestamp
    rec_dir.mkdir(exist_ok=True)
    filepath = rec_dir / "video.mp4"

    if thumbnail_frame:
        (rec_dir / "thumbnail.jpg").write_bytes(thumbnail_frame)

    self._notify(f"Motion detected at {timestamp.replace('_', ' ')}")

    camera = get_camera()
    camera.start()
    camera.record_video(str(filepath), get_settings().recording_duration)
    camera.stop()
    self._free_disk_space()

    with self._lock:
        if self._viewer_count > 0:
            self._set_state(CameraState.STREAMING)
        else:
            self._set_state(CameraState.MONITORING)

    # Analysis runs in background after state transition completes
    threading.Thread(
        target=self._analyze_recording, args=(rec_dir,), daemon=True
    ).start()
```

Note: `_analyze_recording` is added in Task 5. If you're applying tasks in order it will be added next; the thread just won't exist yet when you run this step's tests.

- [ ] **Step 9: Run storage tests — expect all four to pass**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -m pytest tests/test_state_storage.py -v
```

Expected:
```
tests/test_state_storage.py::test_migrate_flat_recordings PASSED
tests/test_state_storage.py::test_migrate_idempotent PASSED
tests/test_state_storage.py::test_get_recordings_lists_subdirectory_items PASSED
tests/test_state_storage.py::test_get_recordings_reads_detections_json PASSED
4 passed in ...
```

- [ ] **Step 10: Run all tests to confirm no regressions**

```bash
python -m pytest tests/ -v
```

Expected: all 6 tests pass.

- [ ] **Step 11: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add backend/state.py backend/tests/test_state_storage.py
git commit -m "feat: refactor recordings to subdirectory layout with auto-migration"
```

---

### Task 5: Post-recording analysis pipeline

**Files:**
- Modify: `backend/state.py` — add `_analyze_recording`

(No automated tests — requires a real MP4 file and the CV2 inference pipeline. Verified manually in Task 9.)

- [ ] **Step 1: Add _analyze_recording to CameraStateMachine**

Add this method after `_record`:

```python
def _analyze_recording(self, rec_dir: Path):
    """Scan 10 evenly-spaced frames from the saved video and write detections.json."""
    video_path = rec_dir / "video.mp4"
    try:
        detector = get_detector()
    except FileNotFoundError:
        logger.warning(
            "Detection models not found; skipping analysis for %s. "
            "Run scripts/download_models.sh to enable detection.",
            rec_dir.name,
        )
        return

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        logger.warning("Could not open %s for detection analysis", video_path)
        return

    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
        if total_frames <= 0:
            logger.warning("No frames found in %s, skipping analysis", video_path)
            return

        num_samples = 10
        indices = [int(i * total_frames / num_samples) for i in range(num_samples)]

        frames_dir = rec_dir / "frames"
        frames_dir.mkdir(exist_ok=True)

        detection_frames = []
        has_human = False
        has_cat = False

        for frame_idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ret, bgr = cap.read()
            if not ret:
                continue
            success, buf = cv2.imencode(".jpg", bgr)
            if not success:
                continue
            frame_bytes = bytes(buf)

            dets = detector.detect(frame_bytes)
            if not dets:
                continue

            for d in dets:
                if d.class_name == "person":
                    has_human = True
                if d.class_name == "cat":
                    has_cat = True

            annotated = detector.annotate(frame_bytes, dets)
            thumb_name = f"{frame_idx:05d}.jpg"
            (frames_dir / thumb_name).write_bytes(annotated)

            timestamp_sec = round(frame_idx / fps, 1)
            detection_frames.append({
                "frame_index": frame_idx,
                "timestamp_sec": timestamp_sec,
                "thumbnail": thumb_name,
                "detections": [
                    {
                        "class": d.class_name,
                        "confidence": round(d.confidence, 3),
                        "box": {
                            "x": round(d.x, 4),
                            "y": round(d.y, 4),
                            "w": round(d.w, 4),
                            "h": round(d.h, 4),
                        },
                    }
                    for d in dets
                ],
            })

        result = {
            "has_human": has_human,
            "has_cat": has_cat,
            "analyzed_at": datetime.now().isoformat(timespec="seconds"),
            "frames": detection_frames,
        }
        (rec_dir / "detections.json").write_text(json.dumps(result, indent=2))
        logger.info(
            "Detection analysis complete for %s: human=%s cat=%s (%d frame(s) with detections)",
            rec_dir.name, has_human, has_cat, len(detection_frames),
        )
    except Exception:
        logger.exception("Detection analysis failed for %s", rec_dir.name)
    finally:
        cap.release()
```

- [ ] **Step 2: Run full test suite — confirm no regressions**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -m pytest tests/ -v
```

Expected: all 6 tests pass.

- [ ] **Step 3: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add backend/state.py
git commit -m "feat: add post-recording subject detection analysis pipeline"
```

---

### Task 6: API endpoint updates

**Files:**
- Modify: `backend/main.py`

- [ ] **Step 1: Add import shutil to main.py**

In `backend/main.py`, add `import shutil` after the `import os` line:

```python
import os
import shutil
import secrets
```

- [ ] **Step 2: Replace delete_recordings**

Replace the entire `delete_recordings` function:

```python
@app.delete("/recordings")
def delete_recordings(ids: list[str]):
    sm = get_state_machine()
    deleted = []
    for rec_id in ids:
        rec_dir = sm.recordings_dir / rec_id
        if rec_dir.is_dir():
            shutil.rmtree(rec_dir)
            deleted.append(rec_id)
    return {"deleted": deleted}
```

- [ ] **Step 3: Replace get_thumbnail**

Replace the entire `get_thumbnail` function:

```python
@app.get("/recordings/{recording_id}/thumbnail")
def get_thumbnail(recording_id: str):
    sm = get_state_machine()
    filepath = sm.recordings_dir / recording_id / "thumbnail.jpg"
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Thumbnail not found"})
    return FileResponse(filepath, media_type="image/jpeg")
```

- [ ] **Step 4: Add detections and frames endpoints (before get_recording)**

Add these two routes after `get_thumbnail` and before `get_recording`:

```python
@app.get("/recordings/{recording_id}/detections")
def get_detections(recording_id: str):
    sm = get_state_machine()
    det_path = sm.recordings_dir / recording_id / "detections.json"
    if not det_path.exists():
        return JSONResponse(status_code=404, content={"error": "Not yet analyzed"})
    return JSONResponse(content=json.loads(det_path.read_text()))


@app.get("/recordings/{recording_id}/frames/{filename}")
def get_detection_frame(recording_id: str, filename: str):
    sm = get_state_machine()
    # Use Path.name to prevent path traversal
    safe_name = Path(filename).name
    frame_path = sm.recordings_dir / recording_id / "frames" / safe_name
    if not frame_path.exists():
        return JSONResponse(status_code=404, content={"error": "Frame not found"})
    return FileResponse(frame_path, media_type="image/jpeg")
```

- [ ] **Step 5: Replace get_recording**

Replace the entire `get_recording` function:

```python
@app.get("/recordings/{recording_id}")
def get_recording(recording_id: str):
    sm = get_state_machine()
    filepath = sm.recordings_dir / recording_id / "video.mp4"
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    return FileResponse(
        filepath,
        media_type="video/mp4",
        filename=f"{recording_id}.mp4",
    )
```

- [ ] **Step 6: Verify the app imports cleanly**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -c "import main; print('OK')"
```

Expected: `OK`

- [ ] **Step 7: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add backend/main.py
git commit -m "feat: update recording API for subdirectory layout; add detections + frames endpoints"
```

---

### Task 7: Frontend types and RecordingList

**Files:**
- Modify: `frontend/src/types.ts`
- Modify: `frontend/src/components/RecordingList.tsx`

- [ ] **Step 1: Replace types.ts**

Replace the entire contents of `frontend/src/types.ts`:

```typescript
export interface Camera {
  id: string;
  name: string;
  url: string;
}

export interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
  has_thumbnail: boolean;
  camera_id?: string;
  camera_name?: string;
  has_human: boolean;
  has_cat: boolean;
  analyzed: boolean;
}

export interface DetectionBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface DetectionItem {
  class: string;
  confidence: number;
  box: DetectionBox;
}

export interface DetectionFrame {
  frame_index: number;
  timestamp_sec: number;
  thumbnail: string;
  detections: DetectionItem[];
}

export interface DetectionResult {
  has_human: boolean;
  has_cat: boolean;
  analyzed_at: string;
  frames: DetectionFrame[];
}
```

- [ ] **Step 2: Add subjectFilter state to RecordingList.tsx**

In `frontend/src/components/RecordingList.tsx`, add this state declaration after `showFilterModal`:

```tsx
const [subjectFilter, setSubjectFilter] = useState<'all' | 'human' | 'cat'>('all');
```

- [ ] **Step 3: Add filteredRecordings derived value**

Add this after the `hasFilter` const:

```tsx
const filteredRecordings = recordings.filter(rec => {
  if (subjectFilter === 'human') return rec.has_human;
  if (subjectFilter === 'cat') return rec.has_cat;
  return true;
});
```

- [ ] **Step 4: Change recordings.map to filteredRecordings.map**

In the `<ul className="recording-list">` section, change:

```tsx
{recordings.map((rec) => (
```

to:

```tsx
{filteredRecordings.map((rec) => (
```

- [ ] **Step 5: Add subject filter bar JSX**

Add this after `{filterModal}` and before the `{editing && recordings.length > 1 ...}` block:

```tsx
<div className="subject-filter">
  <button
    className={`subject-filter-btn ${subjectFilter === 'all' ? 'active' : ''}`}
    onClick={() => setSubjectFilter('all')}
  >All</button>
  <button
    className={`subject-filter-btn ${subjectFilter === 'human' ? 'active' : ''}`}
    onClick={() => setSubjectFilter('human')}
  >👤 Humans</button>
  <button
    className={`subject-filter-btn ${subjectFilter === 'cat' ? 'active' : ''}`}
    onClick={() => setSubjectFilter('cat')}
  >🐱 Cats</button>
</div>
```

- [ ] **Step 6: Add detection badges inside each recording button**

Replace the recording button contents. The full `<button onClick={() => onSelect(rec)} className="recording-button">` block should be:

```tsx
<button onClick={() => onSelect(rec)} className="recording-button">
  {rec.has_thumbnail ? (
    <img
      className="recording-thumbnail"
      src={`${baseUrl}/recordings/${rec.id}/thumbnail`}
      alt=""
    />
  ) : (
    <span className="recording-icon">📹</span>
  )}
  <span className="recording-badges">
    {rec.has_human && <span className="badge badge-human" title="Human detected">👤</span>}
    {rec.has_cat && <span className="badge badge-cat" title="Cat detected">🐱</span>}
  </span>
  <span className="recording-info">
    <span className="recording-time">{rec.timestamp}</span>
    <span className="recording-meta">
      {formatTimeAgo(rec.timestamp)} · {formatSize(rec.size)}
    </span>
  </span>
  <span className="recording-play">▶</span>
</button>
```

- [ ] **Step 7: Verify TypeScript compiles**

```bash
cd /home/michael/dev/pi-monitor-cam/frontend
npm run build 2>&1 | tail -20
```

Expected: build exits 0 with no TypeScript errors.

- [ ] **Step 8: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add frontend/src/types.ts frontend/src/components/RecordingList.tsx
git commit -m "feat: add subject detection badges and filter to RecordingList"
```

---

### Task 8: Video modal detections panel

**Files:**
- Modify: `frontend/src/App.tsx`

- [ ] **Step 1: Update imports**

Replace the React import line and the types import line at the top of `frontend/src/App.tsx`:

```tsx
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Camera, DetectionResult, Recording } from "./types";
```

- [ ] **Step 2: Add detectionResult state and videoRef**

Add these two declarations in the `App` function body, after the `selectedRecording` state:

```tsx
const [detectionResult, setDetectionResult] = useState<DetectionResult | null>(null);
const videoRef = useRef<HTMLVideoElement>(null);
```

- [ ] **Step 3: Add useEffect to fetch detections when a recording is opened**

Add this `useEffect` after the existing `useLayoutEffect`:

```tsx
useEffect(() => {
  if (!selectedRecording) {
    setDetectionResult(null);
    return;
  }
  fetch(`${baseUrl}/recordings/${selectedRecording.id}/detections`)
    .then(res => (res.ok ? res.json() : null))
    .then((data: DetectionResult | null) => setDetectionResult(data))
    .catch(() => setDetectionResult(null));
}, [selectedRecording, baseUrl]);
```

- [ ] **Step 4: Replace the video element in the modal with the split layout**

In the modal JSX, find this block:

```tsx
<video
  src={`${baseUrl}/recordings/${selectedRecording.id}`}
  controls
  autoPlay
  className="modal-video"
/>
```

Replace it with:

```tsx
<div className="modal-body">
  <video
    ref={videoRef}
    src={`${baseUrl}/recordings/${selectedRecording.id}`}
    controls
    autoPlay
    className="modal-video"
  />
  {detectionResult && detectionResult.frames.length > 0 && (
    <div className="detections-panel">
      <h4 className="detections-panel-title">Detections</h4>
      <div className="detection-frames">
        {detectionResult.frames.map(frame => (
          <div
            key={frame.frame_index}
            className="detection-frame"
            onClick={() => {
              if (videoRef.current) {
                videoRef.current.currentTime = frame.timestamp_sec;
              }
            }}
          >
            <img
              src={`${baseUrl}/recordings/${selectedRecording.id}/frames/${frame.thumbnail}`}
              alt={`Detection at ${frame.timestamp_sec}s`}
              className="detection-frame-img"
            />
            <div className="detection-frame-label">
              <span className="detection-frame-time">{frame.timestamp_sec}s</span>
              {frame.detections.map((d, i) => (
                <span key={i} className="detection-label">
                  {d.class === 'person' ? '👤' : '🐱'} {Math.round(d.confidence * 100)}%
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )}
</div>
```

- [ ] **Step 5: Verify TypeScript compiles**

```bash
cd /home/michael/dev/pi-monitor-cam/frontend
npm run build 2>&1 | tail -20
```

Expected: build exits 0 with no TypeScript errors.

- [ ] **Step 6: Commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add frontend/src/App.tsx
git commit -m "feat: add detections panel to video modal"
```

---

### Task 9: Download models and smoke-test

- [ ] **Step 1: Download model files**

```bash
cd /home/michael/dev/pi-monitor-cam
bash scripts/download_models.sh
```

Expected: both files downloaded, script prints "Models are ready".

- [ ] **Step 2: Verify detector loads**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
python -c "from detection import get_detector; d = get_detector(); print('Detector loaded OK')"
```

Expected: `Detector loaded OK`

- [ ] **Step 3: Start the backend and check startup logs**

```bash
cd /home/michael/dev/pi-monitor-cam/backend
source .venv/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8000
```

Expected: server starts; if any pre-existing flat recordings exist, migration log lines appear (`Migrated recording ... to subdirectory layout`). No errors.

- [ ] **Step 4: Verify API shape includes new fields**

In a second terminal:

```bash
curl -s http://localhost:8000/recordings | python3 -m json.tool | head -30
```

Expected: each recording in the array has `has_human`, `has_cat`, and `analyzed` fields.

- [ ] **Step 5: Trigger a test recording and confirm detections.json is written**

Wait for motion to trigger a recording (or shake something in front of the camera), then:

```bash
ls -la /path/to/recordings/$(ls recordings/ | tail -1)/
```

Expected after ~30s recording + analysis time: directory contains `video.mp4`, `thumbnail.jpg`, and `detections.json`. If subjects were detected, also a `frames/` subdirectory.

- [ ] **Step 6: Update README with model download requirement**

Add a **Setup** section to `README.md` (create it if it doesn't exist) noting that model files must be downloaded before first run:

```markdown
## Setup

After cloning, download the MobileNet-SSD model files (~23 MB) needed for subject detection:

```bash
bash scripts/download_models.sh
```

Then build and run normally:

```bash
./run.sh
```
```

- [ ] **Step 7: Final commit**

```bash
cd /home/michael/dev/pi-monitor-cam
git add README.md
git commit -m "docs: add model download step to README"
```
