# Subject Detection Design

**Date:** 2026-05-25
**Status:** Approved

## Overview

Add post-recording subject detection to Cat Cam. After each motion-triggered clip is saved, a background analysis pass scans ~10 frames of the video using MobileNet-SSD (via OpenCV DNN) to detect `person` and `cat` subjects. Results are stored as a sidecar JSON alongside the recording. The UI surfaces detection results as badges on recording cards, a filter toggle, and a detections panel in the video modal showing annotated frame thumbnails.

No change to when or why recordings are triggered — this purely enriches existing recordings.

## Storage Layout

Recordings move from a flat directory of files to one subdirectory per recording:

```
recordings/
  {timestamp}/
    video.mp4
    thumbnail.jpg
    detections.json        ← written after analysis completes (absent if unanalyzed)
    frames/
      003.jpg              ← annotated JPEG, only for frames with detections
      007.jpg
```

The recording ID is the timestamp string (e.g., `2026-05-25_10-30-00`).

### Migration

On `CameraStateMachine.__init__()`, a migration pass runs automatically:

- Scans `recordings/` for flat `.mp4` files
- Creates `recordings/{stem}/` subdirectory
- Moves `{stem}.mp4` → `{stem}/video.mp4`
- Moves `{stem}.jpg` → `{stem}/thumbnail.jpg` (if present)
- Removes the original flat files after a successful move
- Idempotent: skips entries where the subdirectory already exists
- Migrated clips have no `detections.json` and show as unanalyzed in the UI

## Backend

### `backend/detection.py` (new)

`SubjectDetector` class:

- Loads MobileNet-SSD at instantiation from `backend/models/`
- Raises a clear error at startup if model files are missing
- `detect(frame: bytes) -> list[Detection]` — resizes to 300×300, runs inference, filters to `person` and `cat` classes with confidence ≥ 0.5 (configurable), returns list of `Detection(class_name, confidence, box)` where box coords are fractions of frame size (portable across resolutions)
- `annotate(frame: bytes, detections: list[Detection]) -> bytes` — draws bounding boxes with class label on the original-resolution frame, returns JPEG bytes

### `backend/models/` (new)

Two model files (~23 MB total):

- `MobileNetSSD_deploy.prototxt`
- `MobileNetSSD_deploy.caffemodel`

Downloaded via `scripts/download_models.sh` from the OpenCV samples repository. Added to `.gitignore`.

### `backend/state.py` changes

**`_record()`:** After the existing `camera.stop()` → `_free_disk_space()` → state transition sequence completes, spawn a daemon thread running `_analyze_recording(recording_dir)`. The state machine returns to MONITORING/STREAMING immediately; analysis runs in the background.

**`_analyze_recording(recording_dir: Path)`:**

1. Open `video.mp4` with `cv2.VideoCapture`; if it fails to open, log a warning and return without writing `detections.json` (clip will remain "unanalyzed")
2. Extract 10 evenly-spaced frames across the full duration
3. Run `SubjectDetector.detect()` on each frame
4. For frames with detections, run `SubjectDetector.annotate()` and save to `frames/{frame_idx:03d}.jpg`
5. Write `detections.json`:

```json
{
  "has_human": true,
  "has_cat": false,
  "analyzed_at": "2026-05-25T10:31:05",
  "frames": [
    {
      "frame_index": 3,
      "timestamp_sec": 9.0,
      "thumbnail": "003.jpg",
      "detections": [
        {
          "class": "person",
          "confidence": 0.87,
          "box": { "x": 0.21, "y": 0.1, "w": 0.17, "h": 0.58 }
        }
      ]
    }
  ]
}
```

Only frames with at least one detection appear in the `frames` array.

**`get_recordings()`:** Updated to glob subdirectories instead of flat `.mp4` files. Reads `detections.json` if present to populate `has_human`, `has_cat`, `analyzed` flags. Uses `shutil.disk_usage` / `du` on the whole subdirectory for size.

**`_free_disk_space()`:** Updated to use `shutil.rmtree` on subdirectories.

### `backend/settings.py` changes

Add `detection_confidence: float = 0.5` setting.

### `backend/main.py` changes

**Updated endpoints:**

| Endpoint                         | Change                                                         |
| -------------------------------- | -------------------------------------------------------------- |
| `GET /recordings`                | Each item gains `has_human`, `has_cat`, `analyzed` bool fields |
| `GET /recordings/{id}`           | Serve `recordings/{id}/video.mp4`                              |
| `GET /recordings/{id}/thumbnail` | Serve `recordings/{id}/thumbnail.jpg`                          |
| `DELETE /recordings`             | `shutil.rmtree` the subdirectory                               |

**New endpoints:**

| Endpoint                                 | Purpose                                            |
| ---------------------------------------- | -------------------------------------------------- |
| `GET /recordings/{id}/detections`        | Return `detections.json` (404 if not yet analyzed) |
| `GET /recordings/{id}/frames/{filename}` | Serve an annotated detection frame JPEG            |

## Frontend

### `RecordingList.tsx`

- Icon badges on each recording card: person icon if `has_human`, cat icon if `has_cat`; nothing shown for unanalyzed clips
- Filter bar above the list: **All** / **Humans** / **Cats** toggles; client-side filtering against already-fetched list
- Thumbnail URL updated to use `/recordings/{id}/thumbnail`

### Video modal (`App.tsx`)

- On open, fetch `GET /recordings/{id}/detections`
- If response has frames: split layout — video player left, detections panel right
- Detections panel: scrollable vertical list of annotated frame thumbnails (served from `/recordings/{id}/frames/{filename}`); each thumbnail shows timestamp in clip and detection labels (e.g., "9.0s · person 87%")
- Clicking a thumbnail seeks the video player to that timestamp
- If no detections or unanalyzed: full-width player, no panel

## Setup

`scripts/download_models.sh` — downloads model files to `backend/models/`. Must be run before starting the backend for the first time after this feature is added. Add to `README` / `run.sh` pre-flight check.

## Out of Scope

- Real-time detection during streaming or monitoring
- Retroactive detection on pre-existing recordings (migration reorganizes files into subdirectories but does not run detection on them)
- Notifications specifically for subject type (only motion notifications exist today)
- More than 10 frames per clip
