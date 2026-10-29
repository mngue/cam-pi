# Phase 3 Implementation Plan: detection on jupiter

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** jupiter detects cats and people in every clip it stores, within one sync run of the clip arriving, writes detections to `archive.db` tables, promotes thumbnails, notifies on cats, and the Pis turn inference off.

**Architecture:** `catcam/archive/analyze.py`, a clip analyzer over the archive's clip directory and `ArchiveIndex`, reusing `catcam.monitoring.detection` (the ONNX detector) and `catcam.recordings.thumbnails` (ranking) unchanged. The sync runs it after copying. `archive.db` gains v3 tables for frames and detections, migrated from the existing `detections.json` files on first run. The server's `/detections` route reads the tables.

**Tech Stack:** onnxruntime 1.26 (CPU), opencv-python-headless, numpy; SQLite; the existing pytest fakes.

Spec: `docs/superpowers/specs/2026-10-29-jupiter-detection-design.md`.

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`.
- **No Pi code changes.** The only Pi-side change is the `inference_enabled` setting, flipped by the user in Task 7.
- **Privacy:** never open, fetch, decode or display real recordings, thumbnails or frames. Tests generate their own MP4s with cv2 from drawn shapes (`tests/archive_fakes.py:synthetic_clip`) and use a fake detector; the real detector is exercised once, on a synthetic clip, to prove the wiring. The compare step (Task 7) reports counts only.
- `catcam.archive` must not import `catcam.camera`, `catcam.state`, or `catcam.recordings.analyzer`/`repository` (`tests/test_package_boundaries.py`). It may import `catcam.monitoring.detection` and `catcam.recordings.thumbnails`.
- onnxruntime's intra-op threads are capped at 2 on jupiter so detection never takes the whole box from Plex.
- Every file written into a clip directory goes through `.part` + `os.replace()`. `analyzed` flips to 1 only in the transaction that inserts the detections.
- Match the existing style: module docstrings, `logger = logging.getLogger(__name__)`, `from __future__ import annotations`.

---

### Task 0: Prerequisites

- [ ] Phases 1 and 2 running on jupiter (they are)
- [ ] `backend/models/yolo11n.onnx` present on jupiter's dev checkout (`make download-models`; done) and in `/opt/catcam` (the install script runs `make download-models` as `catcam`; add that in Task 6)
- [ ] Branch from `main`; `cd backend && uv run pytest -q` passes (357)

### Task 1: Schema v3 and index methods

**Files:** Modify `backend/catcam/archive/index.py`. Test: `backend/tests/test_archive_index.py`.

- [ ] Migration step 3: `analyzed_at`, `analyzed_by` on `recordings`; `detection_frames` and `detections` tables and indexes from the spec; `user_version = 3`; a fresh DB gets all steps at once (as v2 did)
- [ ] `record_analysis(camera_id, id, *, has_cat, has_human, analyzed_at, analyzed_by, frames)`: one transaction, replaces any prior frames/detections for the clip, sets `analyzed = 1` and the flags. Same `frames` shape as the Pi's `update_analysis` (`frame_index`, `timestamp_sec`, `thumbnail`, `detections: [{class, confidence, box}]`)
- [ ] `get_detections(camera_id, id) -> dict | None`: the node's `/detections` JSON shape (`has_human`, `has_cat`, `analyzed_at`, `frames[]`), `None` if unanalyzed
- [ ] `unanalyzed(camera_id=None, limit=None)` gains the cross-camera form; `pending_count()`; `analyzed_since(ts)` for `/status`
- [ ] `prune()` deletes the clip's frames and detections in its transaction; `upsert()` leaves `analyzed_at`/`analyzed_by` alone when the incoming row is unanalyzed and the stored one was analyzed by jupiter
- [ ] `last_cat_at(camera_id) -> int | None` for the notification cooldown
- [ ] Tests: v2 → v3 migration keeps rows; `record_analysis` round-trips through `get_detections` and is idempotent; prune cascades; a jupiter-analyzed row survives a node refresh upsert; `unanalyzed` bounds and ordering (oldest first so a backlog drains in order)

### Task 2: Synthetic clips and a fake detector for tests

**Files:** Modify `backend/tests/archive_fakes.py`. Test: `backend/tests/test_archive_fakes.py` (small).

- [ ] `synthetic_clip(path, *, frames=30, fps=10, size=(320, 240), moving_box=True) -> Path`: cv2 `VideoWriter` (mp4v) writing drawn frames (a filled rectangle that moves), so `cv2.VideoCapture` reads a real frame count and fps. No camera footage ever
- [ ] `FakeDetector(hits: dict[int, list[Detection]])`: `.detect(frame_bytes)` returns the configured hits for the call index, `.annotate(frame, dets)` returns the frame bytes with a marker appended, `.backend = "fake"`
- [ ] Test: a synthetic clip decodes to the expected frame count

### Task 3: The analyzer

**Files:** Create `backend/catcam/archive/analyze.py`. Test: `backend/tests/test_archive_analyze.py`.

- [ ] `analyze_clip(clip_dir, camera_id, rid, *, index, detector, now) -> AnalysisResult` (`has_cat`, `has_human`, `frames_with_hits`, `thumbnail_promoted`, `error`): the spec's per-clip steps, mirroring `RecordingAnalyzer.analyze` without the Pi DB: 10 evenly spaced frames via cv2 (dedupe indices for short clips as the Pi does), detect, annotate hits into `frames/NNNNN.jpg` (`.part` + replace), score candidates (`thumbnails.score_detections`, `sharpness`, `trigger_candidate` from `thumbnail_sm.jpg`), `pick_best`, write `thumbnail_sm.jpg` if a sample wins (`write_small_thumbnail`), `index.record_analysis`, then `detections.json` and `meta.json`
- [ ] An undecodable video (`total_frames <= 0`, cv2 open failure): `record_analysis` with no frames, `analyzed_by = 'jupiter'`, `error` set and logged; never raises
- [ ] `ArchiveOnnxBackend(_OnnxBackend)` taking `model_path` and `threads` and building the session with `SessionOptions(intra_op_num_threads=threads)`; `build_detector(config) -> SubjectDetector` with `confidence_threshold=config.detection_confidence` and that backend (never `detection.get_detector()`, which reads the Pi's settings). Created once per run; `warm()` loads it before the first clip. `ArchiveConfig.model_path` defaults to `BACKEND_DIR / "models" / "yolo11n.onnx"`; `inference_backend` is `"cpu"` if that file exists else `"disabled"`, and the analyzer is skipped (clips stay `analyzed = 0`) when it doesn't
- [ ] `migrate_json(clips_dir, index)`: for every indexed clip with `analyzed = 1` and no rows in `detection_frames`, read `detections.json` and `record_analysis(..., analyzed_by='node')`; skip and log unreadable files; idempotent
- [ ] `ArchiveConfig` gains `detection_confidence` (0.5) and `analysis_batch` (50); `ntfy_topic` and `notification_cooldown` are already available
- [ ] Tests (synthetic clip + FakeDetector): hits on frames 3 and 7 produce two annotated frames, correct rows, `has_cat` set, the better-scored sample promoted (bytes differ from the trigger), `analyzed` flipped in the same transaction (check via a second connection mid-way is overkill; assert the row after); no hits: no frames dir, trigger thumbnail kept, `analyzed = 1`; undecodable file: marked analyzed with error, no raise; migration fills tables from a hand-written `detections.json` and is idempotent; the real `SubjectDetector` runs once on a synthetic clip without error (skip if the model file is absent)

### Task 4: Sync integration and notifications

**Files:** Modify `backend/catcam/archive/sync.py`, `backend/catcam/archive/__main__.py`; create `backend/catcam/archive/notify.py`. Tests: `backend/tests/test_archive_sync.py`, `backend/tests/test_archive_cli.py`.

- [ ] After `_copy_new`, `CameraSync` analyzes each clip it copied that arrived `analyzed = 0`, then up to `analysis_batch` older unanalyzed clips for this camera, oldest first; counts land in `SyncResult.analyzed` and the summary line
- [ ] `_refresh_analysis` skips rows with `analyzed_by = 'jupiter'` (the node's later analysis must not overwrite jupiter's)
- [ ] `notify.py`: `cat_detected(config, index, camera, rid, now, http)`: posts "Cat on <camera name>" to `ntfy_topic` if `last_cat_at(camera)` is older than `notification_cooldown`; records the time. Uses the same httpx post as `alerts.py`
- [ ] `__main__`: `sync` warms the detector once before the camera loop (skipped with `--dry-run`); new `analyze [--camera ID] [--since YYYY-MM-DD] [--force] [--compare]` command: `--force` re-analyzes already-analyzed clips, `--compare` re-runs detection on node-analyzed clips without writing and prints agreement counts (`has_cat` agree/disagree per camera); the first `sync` or `analyze` after the v3 migration runs `migrate_json`
- [ ] Tests: a clip copied unanalyzed is analyzed in the same run and its summary counts it; a node-refresh after a jupiter analysis changes nothing; the cat notification fires once within the cooldown; `--dry-run` loads no detector; `analyze --compare` writes nothing and reports counts; `migrate_json` runs once

### Task 5: Server routes

**Files:** Modify `backend/catcam/server/archive_routes.py`, `backend/catcam/server/status.py`. Tests: `backend/tests/test_server_recordings.py`, `backend/tests/test_server_app.py`.

- [ ] `/cameras/{id}/recordings/{rid}/detections` serves `index.get_detections`, falling back to `detections.json` when the tables have no rows for an analyzed clip (pre-migration), 404 when unanalyzed
- [ ] `/status`: `inference_backend: "cpu"` when the model file exists else `"disabled"`; `analysis: {pending, analyzed_today}`
- [ ] Tests: detections from tables; fallback to the file; status fields

### Task 6: Install and ops

**Files:** Modify `scripts/install-jupiter.sh`, `Makefile`, `AGENTS.md`, `README.md`.

- [ ] `install-jupiter.sh` runs `make download-models` in `/opt/catcam` as `catcam` (the model is ~10 MB, public) and leaves the archive unit's limits as they are
- [ ] `make archive-analyze ARGS=...` target
- [ ] AGENTS.md jupiter section: detection on jupiter, the tables, the commands, the `inference_enabled` flip; README one line

### Task 7: Rollout (manual, in the spec's order)

- [ ] `make update-jupiter`; the next sync logs the `detections.json` migration count; `make archive-stats` unchanged; `/detections` on a known clip returns the same payload as before
- [ ] `sudoedit /srv/catcam/config.json`: `"analysis_grace_seconds": 0`. Next runs: fresh clips arrive within a run and the summary shows `analyzed N`
- [ ] After a day: `make archive-analyze ARGS="--compare --since <yesterday>"` and read the agreement counts. Expect near-total agreement on `has_cat`; investigate any camera below ~95%
- [ ] Turn `inference_enabled` off on pi4cam (jupiter UI → pi4cam → Settings). Watch a day: pi4cam's `/status` `inference_backend: disabled`, its CPU in Stats drops, jupiter's lists still badge its clips
- [ ] Then venus
- [ ] Confirm a cat clip produces exactly one "Cat on …" ntfy per cooldown

## Verification

- `cd backend && uv run pytest -v` green on jupiter and the Mac
- Task 7 passes; after a week, `/status` `analysis.pending` stays near 0 and the Pis show no analyzer threads
