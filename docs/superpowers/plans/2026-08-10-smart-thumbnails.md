# Smart Thumbnails Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After a recording is analyzed, replace its motion-trigger `thumbnail.jpg` with the most representative sampled frame.

**Architecture:** A new pure module `catcam/recordings/thumbnails.py` owns the ranking rule (subject prominence, then sharpness) and is unit-tested without video, camera, or ONNX models. `CameraStateMachine._analyze_recording()` already decodes 10 sampled frames and runs the detector on each; it accumulates one `Candidate` per frame, calls `pick_best()` after the loop, and overwrites `thumbnail.jpg` with the winner's clean JPEG bytes.

**Tech Stack:** Python 3.13, OpenCV (headless), SQLite via `catcam.recordings.repository`, FastAPI, pytest.

Spec: `docs/superpowers/specs/2026-08-10-smart-thumbnails-design.md`
Issue: [#43](https://github.com/mngue/cam-pi/issues/43)

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`.
- Detections are `catcam.monitoring.detection.Detection` dataclasses with fields `class_name, confidence, x, y, w, h`. Box fields are fractions of image width/height (0.0–1.0).
- `catcam.monitoring.detection.SUBJECT_CLASSES` is the existing `{"person", "cat"}` constant. Reuse it; do NOT define a second copy.
- The detector already discards non-subject COCO classes before returning, so class filtering in the ranking code is defensive only.
- Never delete or rename `frames/*.jpg` — the detail view reads them.
- No frontend changes in this plan.

---

### Task 1: Thumbnail ranking module

**Files:**
- Create: `backend/catcam/recordings/thumbnails.py`
- Test: `backend/tests/test_thumbnail_selection.py`

**Interfaces:**
- Consumes: `Detection` and `SUBJECT_CLASSES` from `catcam.monitoring.detection`.
- Produces:
  - `Candidate` dataclass: `frame_index: int`, `jpeg: bytes`, `subject_score: float`, `sharpness: float`
  - `score_detections(detections: Iterable[Detection]) -> float`
  - `sharpness(bgr_frame) -> float` (takes an HxWx3 BGR numpy array)
  - `pick_best(candidates: Iterable[Candidate]) -> Candidate | None`

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_thumbnail_selection.py`:

```python
import numpy as np
import pytest

from catcam.monitoring.detection import Detection
from catcam.recordings.thumbnails import Candidate, pick_best, score_detections, sharpness


def _det(class_name="cat", confidence=0.9, w=0.2, h=0.2):
    return Detection(class_name=class_name, confidence=confidence, x=0.1, y=0.1, w=w, h=h)


def _cand(index, subject=0.0, sharp=0.0):
    return Candidate(
        frame_index=index,
        jpeg=f"frame-{index}".encode(),
        subject_score=subject,
        sharpness=sharp,
    )


def test_score_is_zero_without_detections():
    assert score_detections([]) == 0.0


def test_bigger_box_scores_higher_at_equal_confidence():
    assert score_detections([_det(w=0.4, h=0.4)]) > score_detections([_det(w=0.1, h=0.1)])


def test_higher_confidence_scores_higher_at_equal_box_size():
    assert score_detections([_det(confidence=0.95)]) > score_detections([_det(confidence=0.55)])


def test_score_uses_the_strongest_subject_in_the_frame():
    dets = [_det(confidence=0.6, w=0.1, h=0.1), _det(confidence=0.95, w=0.5, h=0.5)]
    assert score_detections(dets) == pytest.approx(0.95 * 0.5)


def test_non_subject_classes_do_not_count_as_subjects():
    assert score_detections([_det(class_name="dog")]) == 0.0


def test_sharpness_is_higher_for_a_detailed_frame():
    rng = np.random.default_rng(0)
    detailed = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    flat = np.full((64, 64, 3), 128, dtype=np.uint8)
    assert sharpness(detailed) > sharpness(flat)


def test_subject_frame_beats_a_sharper_empty_frame():
    best = pick_best([_cand(0, subject=0.0, sharp=900.0), _cand(1, subject=0.05, sharp=10.0)])
    assert best.frame_index == 1


def test_highest_subject_score_wins():
    best = pick_best([_cand(0, subject=0.2, sharp=500.0), _cand(1, subject=0.6, sharp=10.0)])
    assert best.frame_index == 1


def test_equal_subject_scores_break_toward_the_sharper_frame():
    best = pick_best([_cand(0, subject=0.4, sharp=10.0), _cand(1, subject=0.4, sharp=99.0)])
    assert best.frame_index == 1


def test_all_empty_frames_fall_back_to_the_sharpest():
    best = pick_best([_cand(0, sharp=10.0), _cand(1, sharp=250.0), _cand(2, sharp=99.0)])
    assert best.frame_index == 1


def test_empty_input_returns_none():
    assert pick_best([]) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_thumbnail_selection.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'catcam.recordings.thumbnails'`

- [ ] **Step 3: Write the implementation**

Create `backend/catcam/recordings/thumbnails.py`:

```python
"""Pick the most representative frame of a recording to use as its thumbnail.

The motion trigger frame is often the worst frame of a clip: the subject is
still entering the frame, or the trigger was a shadow. Analysis already samples
frames from the finished MP4 and runs the detector on them, so ranking those
samples costs almost nothing.

Kept free of camera, video, and model dependencies so the rule is unit-testable.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import sqrt

import cv2

from catcam.monitoring.detection import SUBJECT_CLASSES, Detection


@dataclass(frozen=True)
class Candidate:
    """One sampled frame, already JPEG-encoded, with its ranking inputs."""

    frame_index: int
    jpeg: bytes
    subject_score: float
    sharpness: float


def score_detections(detections: Iterable[Detection]) -> float:
    """Prominence of the strongest cat/person in a frame; 0.0 when there is none.

    Confidence is scaled by the square root of the normalized box area so a
    distant but confident subject is not crushed to nearly zero, while a large
    subject still outranks a small one at equal confidence.
    """
    scores = [
        detection.confidence * sqrt(max(detection.w, 0.0) * max(detection.h, 0.0))
        for detection in detections
        if detection.class_name in SUBJECT_CLASSES
    ]
    return max(scores, default=0.0)


def sharpness(bgr_frame) -> float:
    """Variance of the Laplacian — low for motion-blurred or featureless frames."""
    gray = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def pick_best(candidates: Iterable[Candidate]) -> Candidate | None:
    """Best frame: strongest subject, ties broken by sharpness.

    Frames without a subject score 0.0, so when no frame has a cat or person the
    comparison falls through to sharpness alone. Returns None for no candidates,
    which callers treat as "leave the existing thumbnail alone".
    """
    return max(
        candidates,
        key=lambda candidate: (candidate.subject_score, candidate.sharpness),
        default=None,
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_thumbnail_selection.py -v`
Expected: PASS (11 tests)

- [ ] **Step 5: Commit**

```bash
git add backend/catcam/recordings/thumbnails.py backend/tests/test_thumbnail_selection.py
git commit -m "feat(recordings): add thumbnail frame ranking rule"
```

---

### Task 2: Repository flag update

**Files:**
- Modify: `backend/catcam/recordings/repository.py` (add after `update_size`, around line 184)
- Test: `backend/tests/test_state_storage.py` (append)

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `catcam.recordings.repository.set_has_thumbnail(recording_id: str, has_thumbnail: bool) -> None`

Why: `has_thumbnail` is written once at `insert_recording()` time from whether the trigger wrote a file. A clip that triggered without a thumbnail but later gets one promoted would keep `has_thumbnail = 0` and the frontend would render no preview for a file that exists.

- [ ] **Step 1: Write the failing test**

Append to `backend/tests/test_state_storage.py`:

```python
def test_set_has_thumbnail_flips_the_flag_on_an_existing_row(tmp_path):
    """Analysis can promote a thumbnail for a recording that triggered without one."""
    from catcam.recordings import repository as db

    db.init_db(tmp_path / "recordings.db")
    db.insert_recording("2026-06-01_00-00-00", "2026-06-01 00:00:00", 2048, False)

    db.set_has_thumbnail("2026-06-01_00-00-00", True)

    recs = db.list_recordings()
    assert len(recs) == 1
    assert recs[0]["has_thumbnail"] is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/test_state_storage.py::test_set_has_thumbnail_flips_the_flag_on_an_existing_row -v`
Expected: FAIL — `AttributeError: module 'catcam.recordings.repository' has no attribute 'set_has_thumbnail'`

- [ ] **Step 3: Write the implementation**

In `backend/catcam/recordings/repository.py`, directly after the `update_size` function:

```python
def set_has_thumbnail(recording_id: str, has_thumbnail: bool) -> None:
    """Update the thumbnail flag (used when analysis promotes a better frame)."""
    with _lock:
        _require_conn().execute(
            "UPDATE recordings SET has_thumbnail = ? WHERE id = ?",
            (int(has_thumbnail), recording_id),
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_state_storage.py -v`
Expected: PASS (all tests in the file, including the new one)

- [ ] **Step 5: Commit**

```bash
git add backend/catcam/recordings/repository.py backend/tests/test_state_storage.py
git commit -m "feat(recordings): allow updating has_thumbnail after insert"
```

---

### Task 3: Promote the best frame during analysis

**Files:**
- Modify: `backend/catcam/state/machine.py` (imports near line 22; `_analyze_recording` body, lines ~393–453)
- Test: `backend/tests/test_thumbnail_promotion.py`

**Interfaces:**
- Consumes: `Candidate`, `pick_best`, `score_detections`, `sharpness` from Task 1; `db.set_has_thumbnail` from Task 2.
- Produces: no new public API. Side effect: `rec_dir/thumbnail.jpg` is overwritten when a winner exists.

Note on the existing loop: today it does `if not dets: continue` *before* writing anything, so frames without detections are never JPEG-encoded into a usable candidate. The candidate must be appended **after** `dets = detector.detect(frame_bytes)` but **before** that `continue`, otherwise the "no detections anywhere" fallback has nothing to rank.

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_thumbnail_promotion.py`:

```python
import sys
import types

import cv2
import numpy as np
import pytest

from catcam.monitoring.detection import Detection


@pytest.fixture(autouse=True)
def isolated_db():
    from catcam.recordings import repository as db
    db.close_db()
    yield
    db.close_db()


@pytest.fixture(autouse=True)
def fake_camera_module(monkeypatch):
    fake_camera = types.ModuleType("catcam.camera")
    fake_camera.get_camera = lambda: object()
    fake_camera.is_audio_available = lambda: True
    monkeypatch.setitem(sys.modules, "catcam.camera", fake_camera)
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)
    yield
    sys.modules.pop("catcam.state.machine", None)
    sys.modules.pop("catcam.state", None)


class FakeCapture:
    """Stands in for cv2.VideoCapture over a list of BGR numpy frames."""

    def __init__(self, frames, opened=True):
        self.frames = frames
        self.opened = opened
        self.pos = 0
        self.released = False

    def isOpened(self):
        return self.opened

    def get(self, prop):
        if prop == cv2.CAP_PROP_FRAME_COUNT:
            return len(self.frames)
        if prop == cv2.CAP_PROP_FPS:
            return 10.0
        return 0.0

    def set(self, prop, value):
        self.pos = int(value)

    def read(self):
        if self.pos >= len(self.frames):
            return False, None
        return True, self.frames[self.pos]

    def release(self):
        self.released = True


class StubDetector:
    """Returns canned detections per read order; frames are read index 0..9."""

    def __init__(self, results_by_index):
        self.results_by_index = results_by_index
        self.calls = 0

    def detect(self, frame_bytes):
        result = self.results_by_index.get(self.calls, [])
        self.calls += 1
        return result

    def annotate(self, frame_bytes, detections):
        return b"annotated"


def _flat_frame(value):
    return np.full((64, 64, 3), value, dtype=np.uint8)


def _detailed_frame(seed):
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)


def _setup(tmp_path, monkeypatch, frames, results_by_index, opened=True):
    """Build a state machine with a recording dir holding a trigger thumbnail."""
    from catcam.state import CameraStateMachine

    sm = CameraStateMachine(recordings_dir=str(tmp_path), db_path=tmp_path / "recordings.db")

    rec_dir = tmp_path / "2026-06-01_12-00-00"
    rec_dir.mkdir(exist_ok=True)
    (rec_dir / "video.mp4").write_bytes(b"video")
    (rec_dir / "thumbnail.jpg").write_bytes(b"trigger-frame")

    from catcam.recordings import repository as db
    db.insert_recording("2026-06-01_12-00-00", "2026-06-01 12:00:00", 5, True)

    import catcam.state.machine as machine

    capture = FakeCapture(frames, opened=opened)
    monkeypatch.setattr(machine.cv2, "VideoCapture", lambda path: capture)
    monkeypatch.setattr(machine, "get_detector", lambda: StubDetector(results_by_index))
    return sm, rec_dir, capture


def test_frame_with_a_subject_replaces_the_trigger_thumbnail(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[3] = _detailed_frame(3)
    cat = Detection(class_name="cat", confidence=0.9, x=0.1, y=0.1, w=0.4, h=0.4)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {3: [cat]})
    sm._analyze_recording(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[3])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_clip_without_detections_promotes_the_sharpest_frame(tmp_path, monkeypatch):
    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[7] = _detailed_frame(7)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})
    sm._analyze_recording(rec_dir)

    expected = bytes(cv2.imencode(".jpg", frames[7])[1])
    assert (rec_dir / "thumbnail.jpg").read_bytes() == expected


def test_unreadable_video_leaves_the_trigger_thumbnail_untouched(tmp_path, monkeypatch):
    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, [], {}, opened=False)
    sm._analyze_recording(rec_dir)

    assert (rec_dir / "thumbnail.jpg").read_bytes() == b"trigger-frame"


def test_promotion_marks_the_recording_as_having_a_thumbnail(tmp_path, monkeypatch):
    from catcam.recordings import repository as db

    frames = [_flat_frame(10 + i) for i in range(10)]
    frames[2] = _detailed_frame(2)

    sm, rec_dir, _ = _setup(tmp_path, monkeypatch, frames, {})
    db.set_has_thumbnail("2026-06-01_12-00-00", False)

    sm._analyze_recording(rec_dir)

    recs = db.list_recordings()
    assert recs[0]["has_thumbnail"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd backend && uv run pytest tests/test_thumbnail_promotion.py -v`
Expected: FAIL — `thumbnail.jpg` still contains `b"trigger-frame"` (assertion error on the first two tests; the unreadable-video test may already pass).

- [ ] **Step 3: Add the import**

In `backend/catcam/state/machine.py`, alongside the other `catcam.recordings` imports (near line 22):

```python
from catcam.recordings import repository as db
from catcam.recordings import storage
from catcam.recordings.thumbnails import Candidate, pick_best, score_detections, sharpness
```

- [ ] **Step 4: Collect a candidate per sampled frame**

In `_analyze_recording`, initialize the list next to the existing accumulators:

```python
            detection_frames = []
            candidates: list[Candidate] = []
            has_human = False
            has_cat = False
```

Then inside the `for frame_idx in indices:` loop, replace this:

```python
                dets = detector.detect(frame_bytes)
                if not dets:
                    continue
```

with this:

```python
                dets = detector.detect(frame_bytes)

                # Every sampled frame is a thumbnail candidate, including ones
                # with no detections — a sharp empty frame still beats a blurry
                # one when the clip has no cat or person in it at all.
                candidates.append(
                    Candidate(
                        frame_index=frame_idx,
                        jpeg=frame_bytes,
                        subject_score=score_detections(dets),
                        sharpness=sharpness(bgr),
                    )
                )

                if not dets:
                    continue
```

- [ ] **Step 5: Promote the winner after the loop**

Immediately after the `for frame_idx in indices:` loop ends and before the existing `db.update_analysis(...)` call, insert:

```python
            best = pick_best(candidates)
            if best is not None:
                (rec_dir / "thumbnail.jpg").write_bytes(best.jpeg)
                db.set_has_thumbnail(rec_dir.name, True)
                logger.info(
                    "Promoted frame %d as thumbnail for %s (subject=%.3f sharpness=%.1f)",
                    best.frame_index,
                    rec_dir.name,
                    best.subject_score,
                    best.sharpness,
                )
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_thumbnail_promotion.py -v`
Expected: PASS (4 tests)

- [ ] **Step 7: Run the full backend suite**

Run: `cd backend && uv run pytest -v`
Expected: PASS — no regressions, especially in `test_state_preroll.py` and `test_state_storage.py`.

- [ ] **Step 8: Commit**

```bash
git add backend/catcam/state/machine.py backend/tests/test_thumbnail_promotion.py
git commit -m "feat(recordings): promote best analyzed frame to thumbnail"
```

---

### Task 4: Make browsers revalidate thumbnails

**Files:**
- Modify: `backend/catcam/api/routes/recordings.py:45-54`
- Test: `backend/tests/test_recordings_api.py` (append)

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: no new API. The `GET /recordings/{id}/thumbnail` response gains a `Cache-Control: no-cache` header.

Why: the thumbnail URL is stable but its bytes now change seconds after the recording first appears. `FileResponse` sends an ETag but no `Cache-Control`, so browsers apply heuristic freshness and can pin the blurry trigger frame. `no-cache` means "store it, but revalidate before reuse" — the 304 path still avoids re-sending bytes.

- [ ] **Step 1: Write the failing test**

Append to `backend/tests/test_recordings_api.py` (`recording_client` is the existing helper at the top of that file):

```python
def test_thumbnail_response_asks_browsers_to_revalidate(tmp_path, monkeypatch):
    """Thumbnails are overwritten after analysis, so a cached copy goes stale."""
    client = recording_client(tmp_path, monkeypatch)
    (tmp_path / "event" / "thumbnail.jpg").write_bytes(b"jpeg-bytes")

    response = client.get("/recordings/event/thumbnail")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/test_recordings_api.py::test_thumbnail_response_asks_browsers_to_revalidate -v`
Expected: FAIL — `KeyError: 'cache-control'`

- [ ] **Step 3: Write the implementation**

In `backend/catcam/api/routes/recordings.py`, change the final line of `get_thumbnail`:

```python
    # Analysis overwrites this file a few seconds after the recording appears,
    # so browsers must revalidate rather than pin the trigger frame.
    return FileResponse(
        filepath,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-cache"},
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_recordings_api.py -v`
Expected: PASS (all tests in the file)

- [ ] **Step 5: Run the full backend suite**

Run: `cd backend && uv run pytest -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add backend/catcam/api/routes/recordings.py backend/tests/test_recordings_api.py
git commit -m "fix(api): revalidate recording thumbnails instead of caching them"
```

---

### Task 5: Document the behavior

**Files:**
- Modify: `CLAUDE.md` (the "Recording pipeline" section)

**Interfaces:**
- Consumes: behavior from Tasks 1–4.
- Produces: nothing code-facing.

- [ ] **Step 1: Add the pipeline note**

In `CLAUDE.md`, at the end of the "Recording pipeline" bullet list, add:

```markdown
- After a recording is written, background analysis samples 10 frames and promotes the most representative one over `thumbnail.jpg`, replacing the motion trigger frame. Ranking lives in `catcam/recordings/thumbnails.py`: highest cat/person prominence (confidence × √box area) wins, ties and detection-free clips fall back to sharpness (Laplacian variance). If analysis cannot run, the trigger frame stays.
```

- [ ] **Step 2: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: describe smart thumbnail promotion"
```

---

## Verification

After Task 5, from `backend/`:

```bash
uv run pytest -v
```

All tests must pass. Then, on the Pi, trigger a real recording (walk past the camera) and confirm in the recording list that the thumbnail is sharper than the trigger frame, and that `journalctl` shows a `Promoted frame N as thumbnail` line.
