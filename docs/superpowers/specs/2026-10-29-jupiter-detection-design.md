# Phase 3: detection on jupiter

Date: 2026-10-29

Phases 1 and 2 are running: jupiter holds 14 days of every camera's clips and serves the UI from
them. This phase moves subject detection (cat / person) from the Pis to jupiter.

## Problem

Each Pi runs YOLO11n on its own CPU after every recording: ~600 ms per frame, 10 frames per clip,
so about 6 s of a Pi 4's four cores per clip, several hundred clips a day. That is the single
largest CPU cost on a Pi, it competes with the MJPEG encode that feeds the live view, and it is why
the archive waits up to 15 minutes (`analysis_grace_seconds`) before copying a fresh clip: the
detections and the promoted thumbnail aren't ready sooner.

jupiter measured 48 ms per frame for the same model (`yolo11n.onnx` at 640, ONNX Runtime on the
i5-6500's four cores): 0.5 s per clip, **about 6 CPU-minutes a day for all cameras**. Twelve times
faster than a Pi with headroom to spare for a bigger model.

Detections today also live in each Pi's `recordings.db` and, on jupiter, as copied `detections.json`
files per clip. Anything that asks "when did the cat last appear on any camera" has to open files.

## Goal

- jupiter runs detection on every clip it stores, within seconds of the clip arriving, with the same
  outputs the Pi's analyzer produces today: per-frame detections, `has_cat`/`has_human`, annotated
  frames, and a promoted thumbnail.
- Detections live in `archive.db` tables, queryable across cameras.
- The Pis turn inference off and stop paying for it. Nothing else on a Pi changes.
- "Cat detected" notifications come from jupiter, per clip, in addition to the Pi's "motion" ones.

## What the Pi does with inference off

Already supported, no code change (`state/machine.py`: `if not inference_enabled: skip the analyzer`):

- The clip is recorded and indexed as today, `analyzed = 0`, `has_cat = has_human = 0`.
- `thumbnail.jpg` and `thumbnail_sm.jpg` stay the motion-trigger frame (no promotion).
- `/recordings/{id}/detections` is 404; `/status` reports `inference_backend: "disabled"`.
- The Pi's own UI shows no badges and the trigger thumbnail. That UI is the fallback now, not the
  one you open, so this is acceptable; the badges live on jupiter.

The archive's sync already copies an unanalyzed clip once it is `analysis_grace_seconds` old. With
inference off everywhere, that grace is pure delay and drops to 0 (config, not code).

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Where it runs | A new `catcam.archive.analyze` step, run by the sync right after each clip is copied, in the same oneshot | The clip is on local disk at that moment and the sync already owns the index write. No second service, no queue, no race with retention. At 0.5 s per clip and ~15 clips per 10-minute run it adds seconds to a run. |
| Model | The same `yolo11n.onnx` at 640, same `_OnnxBackend`, same `_postprocess` and `SubjectDetector` | Reuses `catcam.monitoring.detection` unchanged, so jupiter's detections are comparable to the Pis' history. A bigger model is a one-line swap later; measure first. |
| Package boundary | `catcam.monitoring.detection` and `catcam.recordings.thumbnails` import cv2, numpy and onnxruntime only: no camera, no state. `catcam.recordings.analyzer` imports `repository` (the Pi DB) and is **not** reused; the archive gets its own analyzer that writes `archive.db` | Keeps `catcam.archive` free of the camera stack (the boundary test enforces it) and of the Pi's SQLite module globals. |
| Sampling | 10 evenly spaced frames per clip, as the Pi does; the confidence threshold from `archive.detection_confidence` (default 0.5) | Same numbers, same badges. |
| Schema | `detection_frames (camera_id, id, frame_index, timestamp_sec, thumbnail)` and `detections (camera_id, id, frame_index, class_name, confidence, x, y, w, h)` in `archive.db`, shaped like the Pi's tables plus `camera_id`; `recordings` gains `analyzed_at` and `analyzed_by` (`"node"` or `"jupiter"`) | Phase 4's stats are `GROUP BY` over these. `analyzed_by` records which detector produced the row, so a re-analysis pass can target node-produced rows. |
| Existing `detections.json` files | Migrated into the tables on the first run (one pass over the archive, `analyzed_by = "node"`), then the file is kept as a copy and no longer read | The 10k clips already analyzed by the Pis keep their badges. The `detections` route serves from the tables from then on. |
| Thumbnail promotion | Same ranking as the Pi (`thumbnails.pick_best`: detection prominence, then sharpness, the trigger frame competing on sharpness) writes `thumbnail_sm.jpg` via `.part` + `os.replace()`; `analyzed` flips to 1 in the same transaction | The `?v=` immutable-cache contract holds: the file changes once, `analyzed` flips once. jupiter has only the small thumbnail (the full one isn't exposed by the node API), so the trigger candidate is scored from it; the sharpness comparison is then at 320 px for both sides, which is fair. |
| Annotated frames | Written to `frames/NNNNN.jpg` for frames with detections, same names, same `annotate()` | The detection strip in the clip modal works unchanged against jupiter. |
| Notifications | On a clip whose analysis finds a cat (and the camera's previous clip within 5 minutes didn't), post to ntfy: "Cat on Venus" with the camera name; per-camera cooldown `notification_cooldown` (300 s) from the config's `settings` block | The Pi's motion alert says something moved; this says what. Both stay. |
| Re-analysis | `python -m catcam.archive analyze [--camera ID] [--since DATE] [--force]` reruns detection over stored clips (default: only `analyzed = 0`) | Lets a future model upgrade reprocess the window without touching the Pis. |
| Priority | Detection runs inside the sync's unit: `Nice=10`, `CPUWeight=50`, `IOSchedulingClass=idle`, `MemoryMax=2G` | Already set on the archive unit. A Plex transcode wins. onnxruntime's thread pool is capped at 2 intra-op threads so a run never takes the whole box. |
| Detector construction | The archive builds `SubjectDetector(confidence_threshold=config.detection_confidence, backend=ArchiveOnnxBackend(model_path, threads=2))` itself. `ArchiveOnnxBackend` is a small subclass of `_OnnxBackend` that passes `SessionOptions(intra_op_num_threads=2)` and a model path | `detection.get_detector()` reads the Pi's `config.settings` for its threshold and `_OnnxBackend` pins `MODEL_PATH` to the code's `models/` dir with no session options. Subclassing in the archive package keeps the Pi module untouched. The model lives at `<checkout>/backend/models/yolo11n.onnx` on jupiter, read-only under `ProtectSystem=strict`, fetched by the install script. |
| Pi settings | `inference_enabled: false` on each Pi, set through jupiter's relayed Settings modal (phase 2) or the Pi's; `archive.analysis_grace_seconds: 0` on jupiter | The one Pi change in this phase, and it is a setting, reversible from the UI. Turn it off per Pi after jupiter's analyzer has run cleanly for a day on clips the Pi also analyzed, and compare badges. |

## Data

`archive.db` schema v3:

```sql
ALTER TABLE recordings ADD COLUMN analyzed_at TEXT;
ALTER TABLE recordings ADD COLUMN analyzed_by TEXT;   -- 'node' | 'jupiter' | NULL

CREATE TABLE detection_frames (
  camera_id      TEXT NOT NULL,
  id             TEXT NOT NULL,
  frame_index    INTEGER NOT NULL,
  timestamp_sec  REAL NOT NULL,
  thumbnail      TEXT NOT NULL,
  PRIMARY KEY (camera_id, id, frame_index)
);
CREATE TABLE detections (
  camera_id    TEXT NOT NULL,
  id           TEXT NOT NULL,
  frame_index  INTEGER NOT NULL,
  class_name   TEXT NOT NULL,
  confidence   REAL NOT NULL,
  x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
  FOREIGN KEY (camera_id, id, frame_index)
    REFERENCES detection_frames(camera_id, id, frame_index) ON DELETE CASCADE
);
CREATE INDEX det_clip  ON detections(camera_id, id);
CREATE INDEX det_class ON detections(class_name, camera_id, id);
```

`prune()` deletes the clip's frames and detections in the same transaction as the tombstone.

The clip directory is unchanged: `video.mp4`, `thumbnail_sm.jpg`, `frames/`, `meta.json`, and
`detections.json` (now written by jupiter too, as a self-describing copy, so the index can still be
rebuilt from files).

## Flow, per sync run

1. Sync copies new clips as today (newest first). With grace 0, a clip is copied as soon as the node
   lists it, with `analyzed = 0` and the trigger thumbnail.
2. For each clip copied this run, and then for any stored clip with `analyzed = 0` (bounded to 50
   per run so a backlog never stalls the copy), `analyze_clip(camera_id, id)`:
   - decode 10 frames from `video.mp4` with cv2 (as the Pi does),
   - run the detector, write annotated frames for hits,
   - score thumbnail candidates, write `thumbnail_sm.jpg` if a sample wins,
   - in one transaction: insert frames and detections, set `analyzed = 1`, `has_cat`, `has_human`,
     `analyzed_at`, `analyzed_by = 'jupiter'`,
   - write `detections.json` and refresh `meta.json`.
3. Notify once per camera per cooldown if a cat was found.
4. Retention, alerts, as today.

A clip whose video can't be decoded is marked `analyzed = 1` with no detections and logged, so it is
not retried every run; `--force` re-analysis can revisit it.

## The server

- `GET /cameras/{id}/recordings/{rid}/detections` serves from the tables (same JSON shape as the
  node's route, built by the same code shape as `repository.get_recording_detections`), falling back
  to `detections.json` for a clip the migration hasn't reached.
- `GET /status` gains `inference_backend: "cpu"` and `analysis: {pending, analyzed_today}`.
- Nothing else changes: `has_cat`/`has_human`/`analyzed` on the rows are what the lists read.

## Rollout

1. Deploy jupiter with the analyzer but the Pis still analyzing. jupiter re-analyzes nothing (every
   clip arrives `analyzed = 1` from the node); the migration fills the tables from `detections.json`.
   `/detections` now serves from tables. Check the UI is unchanged.
2. Set `analysis_grace_seconds: 0` on jupiter. Fresh clips now arrive within a run of being recorded,
   `analyzed = 0`, and jupiter analyzes them; a minute or two later the node's own analysis refresh
   would have replaced them, but `analyzed_by = 'jupiter'` rows are left alone by the refresh. For a
   day, both detectors run on every clip: compare `has_cat` agreement with
   `python -m catcam.archive analyze --compare`.
3. Turn `inference_enabled` off on pi4cam, watch a day, then venus. The Pis' CPU drops, the live
   view gets smoother, and the archive's lag goes from up to 25 minutes to one sync interval.
4. Later: a bigger model behind the same `SubjectDetector`, measured first.

## Privacy

Detection decodes frames from clips in memory on jupiter, under the `catcam` user, and writes only
annotated JPEGs and rows. Nothing is displayed, logged or sent anywhere but ntfy's text. Claude never
runs the analyzer on real footage: tests use synthetic MP4s generated by cv2 from drawn shapes, and a
fake detector; the compare step's output is counts.

## Out of scope

- Pis pushing clips (phase 4), and any Pi code change at all
- A different model; Coral on jupiter
- Per-cat identity or stats (phase 4 builds on these tables)
