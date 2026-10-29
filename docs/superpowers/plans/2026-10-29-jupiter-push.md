# Phase 4 Implementation Plan: the Pis push clips to jupiter

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each Pi uploads a finished clip to jupiter within seconds, and push becomes the only way clips reach jupiter. jupiter analyzes a clip within a minute. The pull runs as a 30-minute safety net only until each camera's push is proven, then is switched off per camera and deleted (Task 9). A Pi deletes uploaded clips beyond a local buffer only when you turn that on. A clip deleted on jupiter never comes back.

**Architecture:** On jupiter, `catcam/server/ingest.py` adds staged per-file PUTs plus a commit to the :8100 app, authenticated by a per-camera bearer token. A `catcam-analyze.timer` runs pending detection every minute. On the Pi, a new `catcam/upload/` worker thread drains a queue held in `recordings.db` (`uploaded_at IS NULL`), pausing while someone watches. Every path that indexes a new clip uses `ArchiveIndex.insert_unless_pruned`, so a tombstone always wins. The pull gains `pull_delay_seconds`, a per-camera `pull` switch, and never renames over an existing clip. jupiter's Delete and the Pis going headless (`2026-10-29-headless-pis.md`, Tasks 1, 3 and 4) ship inside this phase.

**Tech Stack:** FastAPI/Starlette 0.38 (streamed request bodies), httpx 0.27 (sync client on the Pi), SQLite on both sides, systemd timers, the existing pytest fakes.

Spec: `docs/superpowers/specs/2026-10-29-jupiter-push-design.md`.

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`.
- **Pi code changes, deliberately inert.** Every Pi-side change must be a no-op on a Pi whose `config.json` has no `upload` block: no thread, no requests, no change to cleanup. Test that explicitly.
- **No Pi deletion by default.** `upload.delete_after_upload` defaults to false, and Task 8 doesn't turn it on.
- **Privacy:** never open, fetch, decode or display real recordings, thumbnails or frames. Tests use `tests/archive_fakes.py:fake_bytes` and `synthetic_clip`. Rollout checks are counts, `/status` JSON and summary lines. The token is never printed by tests or logged.
- The token lives in the Pi's top-level `upload` block, never in `settings`, because `GET /settings` returns `settings` to the browser and jupiter relays it. jupiter stores only `upload_token_sha256` and compares with `hmac.compare_digest`.
- `catcam.upload` imports neither `catcam.camera` nor `catcam.state`. It takes `viewer_count` and the repository functions as injected callables (`tests/test_package_boundaries.py`).
- `catcam.archive` and `catcam.server` keep their phase 1 to 3 boundary (no camera stack, no Pi repository).
- Every file written into a clip folder on jupiter goes through `.part` + `os.replace()`. Folders are built aside (`.incoming/` for push, `.tmp/` for pull) and renamed into place without ever replacing an existing folder.
- SQLite writes from the async server run in the threadpool (`run_in_threadpool`), as `set_recording_saved` does.
- Route tests use `tests/helpers.py:loopback_client`.
- Match the existing style: module docstrings, `logger = logging.getLogger(__name__)`, `from __future__ import annotations`.

---

### Task 0: Prerequisites

- [ ] Phases 1 to 3 running on jupiter, both Pis with `inference_enabled: false` (they are)
- [ ] Branch from `main`. `cd backend && uv run pytest -q` passes (398).
- [ ] The headless-Pis plan's Task 2 (frontend) may already be merged. Its Task 1 (Delete) is built right after Task 1 here, and its Tasks 3–4 (API-only Pis) before Task 8.

### Task 1: Schema v4, `insert_unless_pruned`, the pull's rollout rules

**Files:** Modify `backend/catcam/archive/index.py`, `config.py`, `sync.py`, `__main__.py`. Tests: `test_archive_index.py`, `test_archive_config.py`, `test_archive_sync.py`.

- [ ] Migration step 4: `ALTER TABLE recordings ADD COLUMN source TEXT`. `user_version = 4`, and a fresh DB gets every step at once. `_ROW_COLUMNS`, `_row_to_dict` and `upsert` carry `source`. `upsert` keeps an existing non-null `source` when the incoming row has none.
- [ ] `ArchiveIndex.insert_unless_pruned(row) -> bool`: one `INSERT … SELECT … WHERE NOT EXISTS (SELECT 1 FROM pruned WHERE camera_id = ? AND id = ?)`, no read-then-write, and no effect on an existing row (`ON CONFLICT DO NOTHING`). True when it inserted.
- [ ] `_copy_clip` indexes a new clip through `insert_unless_pruned`. If it returns False, remove the folder it just renamed into place and count the clip as skipped. Remove the rule in `_copy_new` that re-copies a tombstoned clip when the node lists it as saved: a tombstone always wins.
- [ ] Camera entries gain `pull` (default true, parsed in `ArchiveConfig`). With `pull: false` the camera's run skips listing, copying, saved mirroring, the analysis refresh and the viewer pause, and does reconcile and the `/status` read only.
- [ ] `ArchiveConfig.pull_delay_seconds` (default 900). In `_copy_new` it replaces the `analysis_grace_seconds` check: skip any clip younger than the delay, analyzed or not. Leave `analysis_grace_seconds` parsed but unused, with a comment saying `pull_delay_seconds` replaced it in phase 4, so an existing config doesn't fail to load.
- [ ] `_copy_clip`: recheck `index.get()` just before downloading and skip if the clip is indexed. Replace the `rmtree(final_dir)` + `os.replace` with a rename that fails if the target exists (`os.rename` onto a non-empty dir raises on Linux). On failure discard `.tmp/` and count the clip as held, not copied.
- [ ] Rows the pull copies get `source = 'pull'`. `SyncResult.fallback` counts copies of clips younger than one day, and the summary line prints `fallback N`. Older copies are backfill, not misses.
- [ ] `reconcile`: skip `*.incoming` folders younger than 1 hour and delete older ones.
- [ ] `stats()` and the `stats` command gain per-camera counts of `push` and `pull` rows from the last 24 hours.
- [ ] Tests: v3 to v4 migration keeps rows. `insert_unless_pruned` on new, tombstoned and existing ids. A clip tombstoned while a fake node blocks mid-download is not indexed and leaves no folder, also when the node lists it as saved. A `pull: false` camera makes no listing request. `pull_delay` skips a young analyzed clip. A clip whose folder appears between listing and rename is counted held and leaves one folder. A fresh `.incoming/` survives reconcile and a 2-hour-old one is removed. `fallback` is counted.

### Task 2: Tokens on jupiter

**Files:** Create `backend/catcam/server/tokens.py`. Modify `backend/catcam/archive/__main__.py`. Tests: `backend/tests/test_server_tokens.py`, `test_archive_cli.py`.

- [ ] `hash_token(token) -> str` (sha256 hex) and `camera_for_token(cameras, camera_id, authorization_header) -> dict | None`: parse `Bearer <token>` and find the camera by id. Return it only if it has `upload_token_sha256` and `hmac.compare_digest` matches.
- [ ] `python -m catcam.archive token <camera_id>`: print a new `secrets.token_urlsafe(32)` and the line `"upload_token_sha256": "<hex>"`. It writes no file, and refuses an id that isn't in `config.json`.
- [ ] `make archive-token ARGS=<camera_id>` runs it as `catcam`, the same way `archive-stats` does.
- [ ] Tests: missing header, malformed header, wrong token, the right token for another camera's id, a camera without a hash, and the success case. The CLI prints a hash that verifies its own token.

### Task 3: The ingest router

**Files:** Create `backend/catcam/server/ingest.py`. Modify `backend/catcam/server/app.py` (include before `mount_static_frontend`, and clean stale staging in the lifespan). Test: `backend/tests/test_server_ingest.py`.

- [ ] A dependency that resolves the camera via `tokens.camera_for_token` and answers `401` otherwise. It validates `{id}` with the pull's `_is_valid_id` and the folder with `safe_recording_dir` (`422`).
- [ ] `POST /ingest/{camera_id}/check`: ≤ 200 `{id, saved}` items. Indexed means `have`. Tombstoned means `decline`, saved or not. Outside `max_age_days` and not saved on the Pi means `decline`. Otherwise `want`, including an old clip the Pi has saved.
- [ ] `PUT /ingest/{camera_id}/{id}/files/{name}`: `name` in `{video.mp4, thumbnail_sm.jpg}`. `409` if the clip is indexed, `410` if it is tombstoned, `507` below `min_free_bytes`. Stream `request.stream()` into `<id>.incoming/<name>.part` with a running sha256 and a 256 MB cap (`413`, part deleted). On a hash mismatch, `422` and the part is deleted. Otherwise `os.replace` it into place. Run the file I/O in the threadpool or use `anyio` file writes so the event loop never blocks on disk.
- [ ] `POST /ingest/{camera_id}/{id}/commit`: an indexed clip answers `200 {"status": "stored"}` and removes the staging folder. Otherwise check each declared file's size and sha256 on disk (`422` if not), require `video.mp4`, and check the `timestamp` parses and its Pi-local wall time equals the id (`422`). Then write `meta.json` (the pull's `_meta` shape plus `source`), rename the folder into place without replacing (if the target exists, treat it as stored), and in the threadpool index the row with `insert_unless_pruned`: `analyzed = 0`, `source = 'push'`, `saved`, `size = directory_size`, `archived_at = last_seen_at = now`. Answer `201`. If it inserted nothing and the clip is tombstoned, remove the folder and answer `410`; if a row already exists, answer `200`.
- [ ] Lifespan: remove `*.incoming/` folders older than 1 hour under every camera folder.
- [ ] Tests: everything in the spec's Testing list for the router, including a delete that lands between the PUTs and the commit. Also a 64 MB streamed PUT through `create_app` (middleware included) whose peak RSS growth stays under 32 MB (`resource.getrusage` before and after, or `tracemalloc` on the route), proving the body isn't buffered. The full sequence check → PUT → PUT → commit leaves exactly the files the pull would, and `ArchiveIndex.get` returns `source = 'push'`.

### Task 4: Analysis every minute, with notifications, and upload health

**Files:** Modify `backend/catcam/archive/__main__.py`, `scripts/install-jupiter.sh`, `Makefile`. Tests: `test_archive_cli.py`.

- [ ] `analyze` with no flags (pending only) calls `notify.cat_detected` per camera for the clips it found cats in, as `cmd_sync` does. `--compare` and `--force` don't notify.
- [ ] `analyze` exits 0 quietly (one INFO line) when nothing is pending or the lock is held.
- [ ] Install script: `catcam-analyze.service` (oneshot, the same user, hardening, `Nice=10`, `CPUWeight=50`, `IOSchedulingClass=idle`, `MemoryMax=2G` and environment as `catcam-archive.service`, `ExecStart=… -m catcam.archive analyze`) plus `catcam-analyze.timer` (`OnUnitActiveSec=1min`, `OnBootSec=2min`). Change `catcam-archive.timer` to `OnUnitActiveSec=30min`.
- [ ] `make analyze-logs`.
- [ ] Upload health in each camera's run: from the `/status` it already reads, alert through `alerts.py` (once a day per cause) on `upload_stalled` (`pending > 0` and `last_success_at` over an hour old, or never with `pending > 0` for an hour since the first sighting, kept in `alert-state.json`) and `upload_unauthorized`. A Pi without an `upload` block (`enabled: false`) raises nothing while its `pull` is true, and `upload_disabled` once its `pull` is false.
- [ ] Tests: each upload-health cause alerts once a day and a healthy block alerts nothing. A pending cat clip analyzed by `main(["analyze"])` posts one notification. A second run with nothing pending posts nothing and exits 0.

### Task 5: The Pi queue

**Files:** Modify `backend/catcam/recordings/repository.py`. Test: `backend/tests/test_recordings_repository.py` (or the existing repository test file).

- [ ] `_migrate()` adds `uploaded_at TEXT` and `upload_result TEXT` if absent, plus `idx_rec_pending`. Keep it idempotent, like the `saved` column.
- [ ] `pending_uploads(limit) -> list[dict]` (newest first), `pending_upload_count()`, and `mark_uploaded(id, result, at)` for `stored`, `have`, `declined` and `rejected`. `uploaded_ids_older_than(cutoff) -> list[str]` returns `stored`, `have` and `declined` only, never saved ones.
- [ ] Tests: migration on a DB created by the old schema keeps rows with `uploaded_at NULL`. Ordering, marking, and `uploaded_ids_older_than` excluding saved and `rejected`.

### Task 6: The Pi upload worker

**Files:** Create `backend/catcam/upload/__init__.py`, `config.py`, `client.py`, `worker.py`. Modify `backend/catcam/app.py` (start and stop in the lifespan), `backend/catcam/state/machine.py` (wake the worker after `insert_recording`, deletion rules in `_free_disk_space`), `backend/catcam/api/routes/status.py` (`upload` block). Tests: `backend/tests/test_upload_worker.py`, `test_upload_config.py`, `test_state_machine*.py`, `test_package_boundaries.py`.

- [ ] `upload/config.py`: `load_upload_config() -> UploadConfig | None` reads `store.load()["upload"]`. It returns None when the block is absent or `enabled` is false. A present but malformed block (missing `url`, `camera_id` or `token`) logs an error and returns None, so a typo never stops recording. `delete_after_upload` defaults to false and `keep_local_days` to 2.
- [ ] `upload/client.py`: `IngestClient(url, camera_id, token, http)` with `check(ids)`, `put_file(id, name, path, sha256, should_abort)` and `commit(id, body)`. `put_file` streams 256 KB chunks from a generator that calls `should_abort()` between chunks and raises `Aborted`. Status codes map to exceptions: `Unauthorized`, `AlreadyStored` (409/200), `Declined` (410), `Retryable` (connection errors, 5xx, 507) and `Rejected` (other 4xx).
- [ ] `upload/worker.py`: `UploadWorker(config, client, *, recordings_dir, viewer_count, repo, clock, sleep)`, a daemon thread with `wake()`, `stop()` and `status() -> dict`. The loop runs the `check` batch every 60 s, takes the newest pending clip, waits while `viewer_count() > 0`, hashes and puts the files and commits, then marks it. Backoff runs from 30 s to 600 s. On `Unauthorized` it stops and keeps the error in `status()`. `Declined` marks the clip `declined`. A missing `video.mp4` marks the clip `rejected` with a warning. A hash mismatch is retried once, then the clip is `rejected`.
- [ ] `app.py`: build and start the worker when `load_upload_config()` returns a config, and stop it on shutdown. `machine.py` calls a module-level `upload.notify_new_clip()` that does nothing when no worker exists.
- [ ] `_free_disk_space`: with no upload config, or with `delete_after_upload` false, the behaviour is byte-for-byte today's. With deletion on, first delete `uploaded_ids_older_than(now - keep_local_days)`. In the low-disk loop, order candidates uploaded first, then un-uploaded. Only below 256 MB delete an un-uploaded clip, logging `deleting <id> before it was uploaded`. Saved clips are never deleted.
- [ ] `/status` gains `upload: {enabled, pending, last_success_at, last_error, paused}`, or `{enabled: false}`.
- [ ] Tests against the real ingest app (`create_app` with a temp archive config, behind `httpx.ASGITransport` wrapped in a sync client, or a threaded uvicorn on a free loopback port if the sync/async bridge proves awkward): every worker behaviour in the spec's Testing list. `_free_disk_space` with a fake `disk_usage` covers each deletion case, and a "no upload block" case asserts the old behaviour exactly. Boundary test: importing `catcam.upload` leaves no `catcam.camera` or `catcam.state` in `sys.modules`.

### Task 7: Docs and ops

**Files:** `AGENTS.md`, `README.md`, the phase 1 spec's phase 4 outline (point to this spec), `docs/architecture/jupiter-architecture.html` (the phase 4 rows and the push arrow become "built").

- [ ] AGENTS.md: a phase 4 paragraph in the jupiter section, saying push is the only path once the pull is retired and a tombstone always wins. Cover `catcam/upload/` in Backend modules, the `upload` block in Key Configuration (with the token warning), the new `/ingest/*` routes on jupiter, and `make analyze-logs`.
- [ ] The rollout commands from the spec, written so each one is yours to run.

### Task 8: Rollout (yours)

Follows the spec's Rollout section. Each step has a check that is counts or JSON only.

- [ ] 1. `make update-jupiter BUILD=1`: `systemctl list-timers` shows `catcam-analyze` every minute and `catcam-archive` every 30 minutes, `/status` is unchanged, and the recordings lists have Edit/Delete (headless-Pis Tasks 1–2).
- [ ] 2. `make deploy` from the laptop: both Pis' `/status` show `upload: {enabled: false}`, their logs show no upload lines, and `http://venus:8000/` is the text page (headless-Pis Tasks 3–4).
- [ ] 3. `make archive-token ARGS=pi4cam` (or the CLI directly). Put the hash into jupiter's `config.json` (`sudoedit`) and the `upload` block into pi4cam's `config.json` over SSH, then restart pi4cam. Within 2 minutes pi4cam's `upload.pending` falls to 0. The next clip has `source = 'push'` on jupiter (`make archive-stats` gains a push/pull column), and `/status analysis.pending` returns to 0 within a minute.
- [ ] 4. `pull_delay_seconds: 1800` in jupiter's archive block. After a day, pi4cam's summary lines read `fallback 0`.
- [ ] 5. The same steps for venus.
- [ ] 6. After a week of `fallback 0` on pi4cam: `"pull": false` on its jupiter camera entry (`sudoedit`). Its summary line shows no listing, and no upload-health alert follows. venus after its own week.
- [ ] 7. With pi4cam's pull off: `delete_after_upload: true` on pi4cam. Its `disk_free_gb` rises over the next day, and its log has no "before it was uploaded" lines.
- [ ] 8. Both cameras a week on `pull: false` with no upload-health alert: build and merge Task 9, then `make update-jupiter`.

### Task 9: Retire the pull (a follow-up change, after step 8's week)

**Files:** `backend/catcam/archive/sync.py` (becomes the maintenance run), `client.py`, `config.py`, `__main__.py`, `backend/catcam/server/archive_routes.py`/`relay.py` (save forwarding), `scripts/install-jupiter.sh`, `Makefile`, AGENTS.md. Tests: the sync tests shrink to reconcile, retention, upload health and alerts.

- [ ] Delete the window listing, `_copy_new`, `_copy_clip`, saved mirroring, the analysis refresh, the viewer pause, the `fallback` count, `pull_delay_seconds` and `analysis_grace_seconds` (an existing config with them still loads). `client.py` keeps `status()` only. The `pull` key is ignored.
- [ ] Stop writing `saved_by_server` and stop forwarding saves to the Pi. The column stays.
- [ ] `python -m catcam.archive maintain` replaces `sync`. `install-jupiter.sh` rewrites `catcam-archive.service` to run it, and `make archive-sync` becomes `make archive-maintain`.
- [ ] Docs: AGENTS.md's jupiter section and the phase 1 spec say the pull is gone and point here.

## Verification

- `uv run pytest -v` green. `pnpm run lint` and the build are untouched (no frontend changes).
- A Pi with no `upload` block: the `_free_disk_space` and `/status` tests show unchanged behaviour, and no thread is started.
- After step 4: every new clip from a pushing Pi has `source = 'push'`, appears in jupiter's UI within ~5 s of the recording finishing, and has its badge within ~70 s.
- A clip deleted in jupiter's UI is gone from jupiter and from the Pi's `/recordings` JSON, and stays gone across the next sync run and a Pi restart.
- After Task 9: the `catcam-archive` journal shows no listing or download requests to any Pi.
