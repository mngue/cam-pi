# Phase 4 Implementation Plan: the Pis push clips to jupiter

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each Pi uploads a finished clip to jupiter within seconds, and push is the only way clips reach jupiter: the pull is deleted in this phase, with no fallback period. jupiter analyzes a clip within a minute. A clip deleted on jupiter never comes back. A Pi deletes uploaded clips beyond a local buffer only when you turn that on.

**Architecture:** On jupiter, `catcam/server/ingest.py` adds staged per-file PUTs plus a commit to the :8100 app, authenticated by a per-camera bearer token, and indexes through `ArchiveIndex.insert_unless_pruned` so a tombstone always wins. A `catcam-analyze.timer` runs pending detection every minute. The sync loses its copy path and becomes `maintain` (reconcile, retention, upload health, alerts). On the Pi, a new `catcam/upload/` worker thread drains a queue held in `recordings.db` (`uploaded_at IS NULL`), pausing while someone watches. jupiter's Delete and the API-only Pis (`2026-10-29-headless-pis.md`) ship in the same rollout.

**Tech Stack:** FastAPI/Starlette 0.38 (streamed request bodies), httpx 0.27 (sync client on the Pi), SQLite on both sides, systemd timers, the existing pytest fakes.

Spec: `docs/superpowers/specs/2026-10-29-jupiter-push-design.md`.

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`.
- **Pi code is inert without config.** Every Pi-side change must be a no-op on a Pi whose `config.json` has no `upload` block: no thread, no requests, no change to cleanup. Test that explicitly.
- **No Pi deletion by default.** `upload.delete_after_upload` defaults to false, and the rollout doesn't turn it on until you choose to.
- **Privacy:** never open, fetch, decode or display real recordings, thumbnails or frames. Tests use `tests/archive_fakes.py:fake_bytes` and `synthetic_clip`. Rollout checks are counts, `/status` JSON and summary lines. The token is never printed by tests or logged.
- The token lives in the Pi's top-level `upload` block, never in `settings`, because `GET /settings` returns `settings` to the browser and jupiter relays it. jupiter stores only `upload_token_sha256` and compares with `hmac.compare_digest`.
- `catcam.upload` imports neither `catcam.camera` nor `catcam.state`. It takes `viewer_count` and the repository functions as injected callables (`tests/test_package_boundaries.py`).
- `catcam.archive` and `catcam.server` keep their phase 1 to 3 boundary (no camera stack, no Pi repository).
- Every file written into a clip folder on jupiter goes through `.part` + `os.replace()`. Folders are built aside (`.incoming/`) and renamed into place without ever replacing an existing folder.
- SQLite writes from the async server run in the threadpool (`run_in_threadpool`), as `set_recording_saved` does.
- Route tests use `tests/helpers.py:loopback_client`.
- Match the existing style: module docstrings, `logger = logging.getLogger(__name__)`, `from __future__ import annotations`.

---

### Task 0: Prerequisites

- [ ] Phases 1 to 3 running on jupiter, both Pis with `inference_enabled: false` (they are)
- [ ] Branch from `main`. `cd backend && uv run pytest -q` passes (398).
- [ ] Order with the headless-Pis plan: its Task 2 (frontend) any time; its Task 1 (Delete) after Task 1 here; its Tasks 3–4 (API-only Pis) before Task 8.

### Task 1: `insert_unless_pruned`, and the pull becomes `maintain`

**Files:** Modify `backend/catcam/archive/index.py`, `sync.py` (or a new `maintain.py`), `client.py`, `config.py`, `__main__.py`, `backend/catcam/server/archive_routes.py` and `relay.py` (save forwarding), `scripts/install-jupiter.sh`, `Makefile`. Tests: `test_archive_index.py`, `test_archive_sync.py` (shrinks to reconcile and retention), `test_archive_cli.py`, `test_server_recordings.py`, `test_package_boundaries.py`.

- [ ] `ArchiveIndex.insert_unless_pruned(row) -> bool`: one `INSERT … SELECT … WHERE NOT EXISTS (SELECT 1 FROM pruned WHERE camera_id = ? AND id = ?)` with `ON CONFLICT DO NOTHING`, no read-then-write. True when it inserted.
- [ ] Create `catcam/archive/layout.py` with `META_NAME`, `THUMBNAIL_NAME`, `DETECTIONS_NAME`, `FRAME_NAME`, `TMP_SUFFIX`, `INCOMING_SUFFIX`, `is_valid_id`, `meta`, `index_row` and `atomic_write_json`. `archive_routes.py`, `analyze.py` and the ingest router import from there, not from `sync.py`.
- [ ] Delete the copy path: the window listing, `_copy_new`, `_copy_clip`, `_fetch_*`, `_refresh_flags`, `_refresh_analysis`, the viewer pause and `analysis_grace_seconds` handling, and the analysis batch inside the run (it moves to `analyze`, Task 4). `client.py` keeps `status()` only.
- [ ] Keep reconcile (re-index from `meta.json`, remove tombstoned leftovers, `.tmp/` leftovers and incomplete folders), with two changes: it re-indexes through `insert_unless_pruned`, and it removes `*.incoming` folders older than 1 hour (younger ones are skipped already, as invalid ids). Keep retention, the per-camera summary line and failure tracking.
- [ ] `config.py`: `page_size` and `analysis_grace_seconds` are ignored if present, so jupiter's current `config.json` still loads.
- [ ] `python -m catcam.archive maintain` replaces `sync` (same flock). `install-jupiter.sh` rewrites `catcam-archive.service` to run it and sets `catcam-archive.timer` to `OnUnitActiveSec=30min`. `make archive-sync` becomes `make archive-maintain`.
- [ ] The server stops forwarding saves to the Pi (`forward_saved` and its lifespan wiring go). `set_saved` is unchanged.
- [ ] Tests: `insert_unless_pruned` on new, tombstoned and existing ids. Reconcile doesn't revive a tombstoned clip whose folder came back. `maintain` makes no listing or download request to a fake node. The tests for the deleted copy path go with it. A fresh `.incoming/` survives reconcile and a 2-hour-old one is removed. Saving on jupiter makes no request to the Pi. jupiter's current config shape loads.

### Task 2: Tokens on jupiter

**Files:** Create `backend/catcam/archive/tokens.py` (in the archive package so the CLI needn't import the server). Modify `backend/catcam/archive/__main__.py`. Tests: `backend/tests/test_archive_tokens.py`.

- [ ] `hash_token(token) -> str` (sha256 hex) and `camera_for_token(cameras, camera_id, authorization_header) -> dict | None`: parse `Bearer <token>` and find the camera by id. Return it only if it has `upload_token_sha256` and `hmac.compare_digest` matches.
- [ ] `python -m catcam.archive token <camera_id>`: print a new `secrets.token_urlsafe(32)` and the line `"upload_token_sha256": "<hex>"`. It writes no file, and refuses an id that isn't in `config.json`.
- [ ] `make archive-token ARGS=<camera_id>` runs it as `catcam`, the same way `archive-stats` does.
- [ ] Tests: missing header, malformed header, wrong token, the right token for another camera's id, a camera without a hash, and the success case. The CLI prints a hash that verifies its own token.

### Task 3: The ingest router

**Files:** Create `backend/catcam/server/ingest.py`. Modify `backend/catcam/server/app.py` (include before `mount_static_frontend`, and clean stale staging in the lifespan). Test: `backend/tests/test_server_ingest.py`.

- [ ] A dependency that resolves the camera via `tokens.camera_for_token` and answers `401` otherwise. It validates `{id}` with `_is_valid_id` (moved from `sync.py` to a shared helper in `catcam/archive/`) and the folder with `safe_recording_dir` (`422`).
- [ ] `POST /ingest/{camera_id}/check`: ≤ 200 `{id, saved}` items. Indexed means `have`. Tombstoned means `decline`, saved or not. Outside `max_age_days` and not saved on the Pi means `decline`. Otherwise `want`, including an old clip the Pi has saved.
- [ ] `PUT /ingest/{camera_id}/{id}/files/{name}`: `name` in `{video.mp4, thumbnail_sm.jpg}`. `409` if the clip is indexed, `410` if it is tombstoned, `507` below `min_free_bytes`. Stream `request.stream()` into `<id>.incoming/<name>.part` with a running sha256 and a 256 MB cap (`413`, part deleted). On a hash mismatch, `422` and the part is deleted. Otherwise `os.replace` it into place. Run the file I/O in the threadpool or use `anyio` file writes so the event loop never blocks on disk.
- [ ] `POST /ingest/{camera_id}/{id}/commit`: an indexed clip answers `200 {"status": "stored"}` and removes the staging folder. Otherwise check each declared file's size and sha256 on disk (`422` if not), require `video.mp4`, and check the `timestamp` parses and its Pi-local wall time equals the id (`422`). Then write `meta.json` (today's `_meta` shape), rename the folder into place without replacing (if the target exists, treat it as stored), and in the threadpool index the row with `insert_unless_pruned`: `analyzed = 0`, `saved`, `size = directory_size`, `archived_at = last_seen_at = now`. Answer `201`. If it inserted nothing and the clip is tombstoned, remove the folder and answer `410`; if a row already exists, answer `200`.
- [ ] `PUT` and `commit` apply `check`'s decline rule and answer `410` for a declined clip. Each `PUT` writes `<name>.<secrets.token_hex(4)>.part`.
- [ ] Add `/ingest/{rest:path}` to `app.py`'s unknown-API-path guard.
- [ ] Lifespan: remove `*.incoming/` folders older than 1 hour under every camera folder.
- [ ] Tests: everything in the spec's Testing list for the router, including a delete that lands between the PUTs and the commit. Also a 64 MB streamed PUT through `create_app` (middleware included) whose peak RSS growth stays under 32 MB (`resource.getrusage` before and after, or `tracemalloc` on the route), proving the body isn't buffered. The full sequence check → PUT → PUT → commit leaves exactly the files the pull left (`video.mp4`, `thumbnail_sm.jpg`, `meta.json`), so the server's archive routes serve it unchanged.

### Task 4: Analysis every minute, with notifications, and upload health

**Files:** Modify `backend/catcam/archive/__main__.py`, the `maintain` module, `alerts.py`, `scripts/install-jupiter.sh`, `Makefile`. Tests: `test_archive_cli.py`, `test_archive_alerts.py`.

- [ ] `analyze` with no flags takes at most `analysis_batch` pending clips (oldest first, as `unanalyzed()` orders them; `--limit` overrides), counts them before building the detector, and calls `notify.cat_detected` per camera for the cat clips recorded in the last hour (`NOTIFY_MAX_AGE_SECONDS = 3600`). It needs the camera list, so `main` passes it. `--compare` and `--force` don't notify.
- [ ] `analyze` exits 0 quietly (one INFO line) when nothing is pending or the lock is held, and exits 0 with a warning when the model is missing, so a timer firing every minute never marks the unit failed for a known state.
- [ ] Install script: `catcam-analyze.service` (oneshot, the same user, hardening, `Nice=10`, `CPUWeight=50`, `IOSchedulingClass=idle`, `MemoryMax=2G` and environment as `catcam-archive.service`, `ExecStart=… -m catcam.archive analyze`) plus `catcam-analyze.timer` (`OnUnitActiveSec=1min`, `OnBootSec=2min`).
- [ ] `make analyze-logs`.
- [ ] Upload health in `maintain`: one `/status` GET per camera. `record_failure` with the reason when the Pi is unreachable, `upload` is missing or `enabled` is false, `last_error` is `unauthorized`, or `pending > 0` and `last_success_at` is missing or over an hour old; `record_success` otherwise. `camera_alerts` is unchanged except its message ("isn't archiving" for "hasn't synced"), so it fires after `alert_after_hours`.
- [ ] Tests: each upload-health cause records a failure and a healthy block a success. A pending cat clip analyzed by `main(["analyze"])` posts one notification, a two-hour-old one posts none. A second run with nothing pending never builds the detector and exits 0. The batch cap holds.

### Task 5: The Pi queue

**Files:** Modify `backend/catcam/recordings/repository.py`. Test: `backend/tests/test_recordings_repository.py` (or the existing repository test file).

- [ ] `_migrate()` adds `uploaded_at TEXT` and `upload_result TEXT` if absent, plus `idx_rec_pending`. Keep it idempotent, like the `saved` column.
- [ ] `pending_uploads(limit) -> list[dict]` (newest first), `pending_upload_count()`, and `mark_uploaded(id, result, at)` for `stored`, `have`, `declined` and `rejected`. `uploaded_ids_older_than(cutoff) -> list[str]` returns `stored`, `have` and `declined` only, never saved ones. `uploaded_ids() -> set[str]` for the cleanup's filter.
- [ ] Tests: migration on a DB created by the old schema keeps rows with `uploaded_at NULL`. Ordering, marking, and `uploaded_ids_older_than` excluding saved and `rejected`.

### Task 6: The Pi upload worker

**Files:** Create `backend/catcam/upload/__init__.py`, `config.py`, `client.py`, `worker.py`. Modify `backend/catcam/app.py` (start and stop in the lifespan), `backend/catcam/state/machine.py` (wake the worker after `insert_recording`, deletion rules in `_free_disk_space`), `backend/catcam/api/routes/status.py` (`upload` block). Tests: `backend/tests/test_upload_worker.py`, `test_upload_config.py`, `test_state_machine*.py`, `test_package_boundaries.py`.

- [ ] `upload/config.py`: `load_upload_config() -> UploadConfig | None` reads `store.load()["upload"]`. It returns None when the block is absent or `enabled` is false. A present but malformed block (missing `url`, `camera_id` or `token`) logs an error and returns None, so a typo never stops recording. `delete_after_upload` defaults to false and `keep_local_days` to 2.
- [ ] `upload/client.py`: `IngestClient(url, camera_id, token, http)` with `check(ids)`, `put_file(id, name, path, sha256, should_abort)` and `commit(id, body)`. `put_file` streams 256 KB chunks from a generator that calls `should_abort()` between chunks and raises `Aborted`. Status codes map to exceptions: `Unauthorized`, `AlreadyStored` (409/200), `Declined` (410), `Retryable` (connection errors, 5xx, 507) and `Rejected` (other 4xx).
- [ ] `upload/worker.py`: `UploadWorker(config, client, *, recordings_dir, viewer_count, repo, clock, sleep)`, a daemon thread with `wake()`, `stop()` and `status() -> dict`. Each pass takes up to 200 pending clips newest first, sends them through `check`, marks `have`/`decline`, then for each `want` waits while `viewer_count() > 0`, hashes and puts the files and commits, then marks it. An empty queue sleeps until `wake()` or 60 s. Backoff runs from 30 s to 600 s. On `Unauthorized` it stops and keeps the error in `status()`. `Declined` marks the clip `declined`. A missing `video.mp4` marks the clip `rejected` with a warning. A hash mismatch is retried once, then the clip is `rejected`.
- [ ] `app.py`: build and start the worker when `load_upload_config()` returns a config, and stop it on shutdown. `machine.py` calls a module-level `upload.notify_new_clip()` that does nothing when no worker exists.
- [ ] `_free_disk_space`: with no upload config the behaviour is byte-for-byte today's. With upload on, the `retention_days` rule only deletes ids in `uploaded_ids()`. With `delete_after_upload` on as well, first delete `uploaded_ids_older_than(now - keep_local_days)`. In the low-disk loop, order candidates uploaded first, then un-uploaded. Only below 256 MB delete an un-uploaded clip, logging `deleting <id> before it was uploaded`. Saved clips are never deleted.
- [ ] `/status` gains `upload: {enabled, pending, last_success_at, last_error, paused}`, or `{enabled: false}`.
- [ ] Tests against the real ingest app (`create_app` with a temp archive config, behind `httpx.ASGITransport` wrapped in a sync client, or a threaded uvicorn on a free loopback port if the sync/async bridge proves awkward): every worker behaviour in the spec's Testing list. `_free_disk_space` with a fake `disk_usage` covers each deletion case, and a "no upload block" case asserts the old behaviour exactly. Boundary test: importing `catcam.upload` leaves no `catcam.camera` or `catcam.state` in `sys.modules`.

### Task 7: Docs and ops

**Files:** `AGENTS.md`, `README.md`, the phase 1 spec's phase 4 outline (point to this spec), `docs/architecture/jupiter-architecture.html` (the pull arrow goes, the push arrow becomes "built").

- [ ] AGENTS.md's jupiter section: the pull is gone, push is the only path, and a tombstone always wins. Cover `catcam/upload/` in Backend modules, the `upload` block in Key Configuration (with the token warning), the `/ingest/*` routes, `maintain`, `make archive-token`, `make archive-maintain` and `make analyze-logs`.
- [ ] The rollout commands from the spec, written so each one is yours to run.

### Task 8: Rollout (yours)

Follows the spec's Rollout section. Each step has a check that is counts or JSON only.

- [ ] 1. `make archive-token ARGS=pi4cam` and `ARGS=venus`. Hashes into jupiter's `config.json` (`sudoedit`), `upload` blocks into each Pi's `config.json` over SSH. Nothing restarts.
- [ ] 2. Merge, then `make update-jupiter BUILD=1`, and go straight on to step 3. `systemctl list-timers` shows `catcam-analyze` every minute and `catcam-archive` every 30 minutes, the `catcam-archive` journal shows `maintain` with no downloads, and the recordings lists have Edit/Delete.
- [ ] 3. `make deploy` from the laptop. Both Pis' `/status` show `upload.enabled: true` and `pending` falling to 0 within a few minutes, `http://venus:8000/` is the text page, and `/status analysis.pending` on jupiter returns to 0 within a minute of each new clip.
- [ ] 4. When you want it: `delete_after_upload: true` on pi4cam and restart it. Its `disk_free_gb` rises over the next day, and its log has no "before it was uploaded" lines.

## Verification

- `uv run pytest -v` green. `pnpm run lint` and the build pass (the headless-Pis frontend changes).
- A Pi with no `upload` block: the `_free_disk_space` and `/status` tests show unchanged behaviour, and no thread is started.
- After step 3: every new clip appears in jupiter's UI within ~5 s of the recording finishing and has its badge within ~70 s.
- A clip deleted in jupiter's UI is gone from jupiter and from the Pi's `/recordings` JSON, and stays gone across a Pi restart.
