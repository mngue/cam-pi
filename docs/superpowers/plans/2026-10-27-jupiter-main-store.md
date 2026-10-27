# jupiter Main Store, Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** jupiter pulls the last 30 days of recordings (plus every saved clip) from every camera node over the tailnet into `/srv/catcam`, on a 10-minute systemd timer, without changing anything on the Pis. The index it builds is the database phase 2 will serve the UI from.

**Architecture:** A `CATCAM_DATA_DIR` setting so data lives outside the checkout, then a new `catcam/archive/` package: a config loader, an httpx client for the existing node API, a SQLite index (`archive.db`) with keyset paging, a per-camera sync, retention with tombstones, and a `python -m catcam.archive` CLI. It runs as a hardened oneshot under a `catcam` system user from a production checkout at `/opt/catcam`. It never imports `catcam.camera` or `catcam.state`.

**Tech Stack:** Python 3.11+ (uv-managed 3.13 on jupiter for both dev and production, never the system interpreter), httpx (sync client), SQLite, pytest with `httpx.MockTransport`, systemd.

Spec: `docs/superpowers/specs/2026-10-27-jupiter-main-store-design.md`. Phases 2–4 are outlined there and get their own plans later.

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`.
- **Never** write, delete or POST to a camera node. Phase 1 only makes GET requests.
- Recordings and images are private footage. `.claude/settings.json` denies reading `*.mp4` and `*.jpg` files, and `/srv/catcam` is unreadable to `michael` by design. Check copies with `ffprobe` (run as `catcam`), sizes, `meta.json` and the `stats` command, never by opening the media.
- The node API returns offset-aware ISO timestamps and accepts them back as `before`/`after` (`catcam/recordings/timestamps.py`). Pass them through unchanged, via httpx `params=`.
- `/recordings` returns `limit + 1` rows internally and exposes `has_more`. Page with `before=<oldest timestamp on this page>`.
- Pause on `/status` `viewer_count > 0`, not `mode`: `mode` reads `"recording"` while someone watches a clip being recorded.
- The listing's `size` is the recording directory, not the video. Verify downloads against `Content-Length`.
- Order, page and age-check by the epoch `ts`, never by timestamp text (DST).
- Copy newest first. Write the tombstone before deleting a directory, and every file into a clip through `.part` + `os.replace()`.
- On jupiter, uv may only use uv-managed Pythons (`python-preference = "only-managed"`). Never `/usr/bin/python3`.
- Every `archive.db` index column is ascending; `DESC` index columns force a temp sort.
- Frame files come from `detections.json` `frames[].thumbnail` (e.g. `00042.jpg`). Only frames that had detections exist, so fetch exactly those.
- Node URLs are tailnet names (`http://venus:8000`). jupiter is a tailnet device, so the allowlist admits it.
- Match the existing style: module docstrings, `logger = logging.getLogger(__name__)`, `from __future__ import annotations`.

---

### Task 0: Dev prerequisites (manual, on jupiter)

jupiter already has the dev checkout at `~/dev/cam-pi`, uv, Node 24, pnpm, and `~/.config/uv/uv.toml` with `python-preference = "only-managed"`; `backend/.venv` runs a uv-managed 3.13.

- [ ] Work on a branch from `main`
- [ ] `cd backend && uv sync --dev && uv run pytest -q` passes on x86. Investigate any failure before going on.
- [ ] Reachability: `curl -s http://venus:8000/status` and `curl -s 'http://pi4cam:8000/recordings?limit=1'` both return JSON, not 403

### Task Q1: Count recordings in SQL (independent)

**Files:**
- Modify: `backend/catcam/recordings/repository.py`, `backend/catcam/api/routes/status.py`, `backend/catcam/state/machine.py`
- Test: `backend/tests/test_status_health.py` or `backend/tests/test_recordings_api.py`

- [ ] Add `repository.count_recordings() -> int` (`SELECT COUNT(*) FROM recordings`)
- [ ] Use it for `recording_count` in `/status` and in the resource sampler, instead of `len(get_recordings())`. Keep the field: `resource_samples` stores it.
- [ ] Test: `/status` reports the count for a DB with a few rows

### Task Q2: Poll only the newest recordings page (independent)

**Files:**
- Modify: `frontend/src/hooks/useRecordings.ts` (and `RecordingList.tsx` if the hook's shape changes)

- [ ] Drop `refetchInterval` from the infinite query. Poll the first page (same filters, no cursor) every 30 s with a plain query and merge its rows into the cached pages by `id`: new rows prepend to page 0, existing rows take the fresh flags (`analyzed`, `has_cat`, `saved`), so the thumbnail `?v=` key still flips.
- [ ] Check in the browser's network panel that scrolling ten pages no longer means ten requests every 30 s
- [ ] `pnpm run lint` and the Prettier check pass

### Task 1: `CATCAM_DATA_DIR`

**Files:**
- Create: `backend/catcam/config/paths.py`
- Modify: `backend/catcam/config/store.py`, `backend/catcam/state/machine.py` (and wherever it's constructed), `backend/catcam/monitoring/detection.py`, `backend/scripts/index_recordings.py`, `backend/scripts/faststart_recordings.py`, `backend/scripts/shrink_thumbnails.py`, `Makefile` (`download-models`)
- Test: `backend/tests/test_data_dir.py`

- [ ] `paths.data_dir()` returns `Path(os.environ["CATCAM_DATA_DIR"])` when set, else `backend/`. Derive `config.json`, the legacy `settings.json`/`cameras.json`, `recordings/`, `recordings.db` and `models/` from it.
- [ ] `store.CONFIG_FILE` and the legacy paths come from it. Keep them module attributes so `tests/conftest.py`'s `monkeypatch.setattr(store, "CONFIG_FILE", ...)` keeps working.
- [ ] The state machine's default recordings dir becomes `data_dir() / "recordings"` instead of a path relative to the working directory. On the Pis the unit's working directory is `backend/`, so nothing moves.
- [ ] `detection.MODELS_DIR`, the three scripts' defaults and `make download-models` use the same directory. `frontend/dist` is code, not data, and stays where it is.
- [ ] Tests: unset means `backend/`, set means everything under the given directory, and a config save under a set data dir writes there
- [ ] AGENTS.md: one line under Key Configuration

### Task 2: Archive config

**Files:**
- Create: `backend/catcam/archive/__init__.py`, `backend/catcam/archive/config.py`
- Test: `backend/tests/test_archive_config.py`

- [ ] `ArchiveConfig` frozen dataclass: `clips_dir: Path` (default `data_dir() / "clips"`), `max_age_days: int = 30`, `max_bytes: int = 100 GiB`, `min_free_bytes: int = 20 GiB`, `analysis_grace_seconds: int = 900`, `page_size: int = 200`, plus a `db_path` property of `data_dir() / "archive.db"`
- [ ] `load_archive_config() -> tuple[ArchiveConfig, list[dict]]` reads `store.load(migrate=False)` and returns the `archive` block with defaults applied, plus `cameras`. It skips cameras with an empty `url`.
- [ ] Raise `ArchiveConfigError` when `config.json` doesn't exist or the loaded document has no `archive` dict. Check `store.CONFIG_FILE.exists()` first so the message can tell a missing file from a missing or corrupt block.
- [ ] Tests: defaults with an empty `archive` block, missing file and missing block both raise, overrides, empty-url cameras dropped, an unknown `archive` key ignored, and a `store.save()` round trip keeps the `archive` block

### Task 3: Node client

**Files:**
- Create: `backend/catcam/archive/client.py`, `backend/tests/archive_fakes.py`
- Test: `backend/tests/test_archive_client.py`

- [ ] `NodeClient(base_url: str, http: httpx.Client)` with:
  - `status() -> dict` (raises on error)
  - `iter_recordings(page_size) -> Iterator[dict]`, newest first, following `before` until `has_more` is false
  - `detections(recording_id) -> dict | None` (`None` on 404)
  - `download(path, dest: Path) -> int | None`: streams to `dest.with_suffix(dest.suffix + ".part")`, checks the byte count against `Content-Length` (remove the `.part` and raise on a short read), `os.replace()`s it into place, and returns the byte count, or `None` on 404
  - Query strings go through `params=`
- [ ] Build the default `httpx.Client` with `timeout=httpx.Timeout(10.0, read=60.0)` in one factory function so tests can inject `httpx.MockTransport`
- [ ] `tests/archive_fakes.py`: a fake node with an in-memory `{id: row}` plus file bytes behind a `MockTransport` handler implementing `/status` and the five recording GET routes, `limit`/`before` paging, `has_more`, 404s, a settable `viewer_count` and `mode`, and a switch to truncate a body. Every later task uses it.
- [ ] Tests: paging across 3 pages (with a `+01:00` offset in one timestamp), a 404 download returns `None` and leaves no `.part` file, a short body raises and leaves no file, and `detections` returns `None` on 404

### Task 4: Archive index

**Files:**
- Create: `backend/catcam/archive/index.py`
- Test: `backend/tests/test_archive_index.py`

- [ ] `ArchiveIndex(db_path)` creating the `recordings`, `pruned` and `sync_state` tables and the five indexes from the spec, with WAL, `busy_timeout = 5000`, and migrations keyed on `PRAGMA user_version` (step 1 is the initial schema)
- [ ] Methods: `get(camera_id, id)`, `upsert(row)` (also deletes any `pruned` row for it), `update_flags(camera_id, id, *, saved, analyzed, has_cat, has_human, last_seen_at)`, `unanalyzed(camera_id)`, `is_pruned(camera_id, id)`, `oldest_unsaved(limit)`, `unsaved_older_than(ts)`, `prune(camera_id, id, *, reason, at)` (moves the row to `pruned` in one transaction), `index_from_meta(camera_id, meta)` for reconcile, `total_bytes()`, `stats()` (per camera: count, bytes, oldest, newest, last success, last error), `record_success(camera_id, at)`, `record_failure(camera_id, error, at)`, `due_alerts(now, after_hours)` and `mark_alerted(camera_id, at)`
- [ ] `page(*, cursor=None, camera_id=None, subject=None, saved=None, limit=20) -> tuple[list[dict], str | None]` with the keyset query from the spec, `limit + 1` rows for the next-page check, and an opaque base64url cursor of `(ts, camera_id, id)`
- [ ] Tests: upsert is idempotent and clears a tombstone, `prune` moves the row and `total_bytes`/`stats` drop it, `oldest_unsaved` orders by `ts` across cameras (a pair either side of a DST fall-back) and excludes saved clips, `page` returns every row exactly once across pages when two cameras share a second, and `EXPLAIN QUERY PLAN` for each `page` shape uses an index and has no `TEMP B-TREE`

### Task 5: Sync one camera

**Files:**
- Create: `backend/catcam/archive/sync.py`
- Test: `backend/tests/test_archive_sync.py`

- [ ] `sync_camera(camera, client, index, config, *, now, clock=time.monotonic, dry_run=False, limit=None) -> SyncResult` (copied, skipped, refreshed and bytes counts), following steps 1–5 in the spec's `sync.py` section:
  - Reconcile first: delete any `<clips_dir>/<camera_id>/*.tmp/`, re-index clip directories that have `meta.json` but no row, delete those without one, and delete directories whose clip is tombstoned
  - List newest-first until clips fall outside `max_age_days`, plus one `?saved=true` listing; copy newest first
  - Build each clip in `<id>.tmp/`: video, then thumbnail (a 404 is fine), then detections and frames if analyzed, then `meta.json`. `os.replace()` the directory into place, then `index.upsert` with the directory's size.
  - Skip tombstoned clips unless the node now lists them as saved, unsaved clips older than `max_age_days` (by `ts`), and unanalyzed clips younger than `analysis_grace_seconds`
  - Check free space on `clips_dir` before each clip. Below `min_free_bytes`, raise `DiskLow` for the caller.
  - Re-check `status()` before a clip once 15 s of `clock` have passed since the last check, and stop this camera if `viewer_count > 0`
  - `limit` caps how many clips are copied, for the first manual runs
- [ ] `refresh_analysis`: for index rows with `analyzed = 0` that the node now lists as analyzed, fetch `detections.json`, the frames and `thumbnail_sm.jpg` into the existing directory (each through `.part` + `os.replace()`), rewrite `meta.json` and update the row
- [ ] Saved, analyzed, `has_cat`, `has_human` and `last_seen_at` update from the listing for every clip the node still lists
- [ ] `index.record_success` at the end of a camera's sync, `index.record_failure` on any error that stops it
- [ ] Tests (fake node + `tmp_path`): young unanalyzed clips skipped, an old one copied, a later analysis refresh (thumbnail replaced too), out-of-window clips skipped unless saved, tombstoned clips not recopied unless now saved, killed-copy recovery, reconcile (re-index from `meta.json`, delete incomplete, delete tombstoned leftovers), listing stops at the window edge but finds old saved clips, a 404 mid-run, a viewer pauses it (also while the node is `recording`), the 15 s re-check (with a fake clock), offline returns cleanly and records a failure, the saved mirror then freeze, newest-first order, `limit`, `dry_run` writes nothing, and the `DiskLow` stop

### Task 6: Retention

**Files:**
- Create: `backend/catcam/archive/retention.py`
- Test: `backend/tests/test_archive_retention.py`

- [ ] `enforce(index, config, *, now, disk_free=shutil.disk_usage) -> int` (bytes freed) first prunes unsaved clips older than `max_age_days` (`reason="age"`), then the oldest unsaved clips across all cameras (`reason="size"`) until `total_bytes() <= max_bytes` and free ≥ `min_free_bytes`. Each prune calls `index.prune` first, then deletes the directory. If only saved clips remain, it logs a warning, the same way as `_free_disk_space`.
- [ ] Inject `disk_free` so tests don't depend on the real disk
- [ ] Tests: age pruning removes unsaved clips past the window and keeps saved ones, pruned clips land in `pruned` with the right reason, over the cap prunes the oldest first across two cameras, saved clips are never pruned, the warning fires when only saved clips remain, and under the cap is a no-op

### Task 7: CLI

**Files:**
- Create: `backend/catcam/archive/__main__.py`
- Modify: `backend/tests/test_package_boundaries.py`
- Test: `backend/tests/test_archive_cli.py`

- [ ] `sync [--camera ID] [--limit N] [--dry-run]`: loads the config (on `ArchiveConfigError`, log it and exit 2 before opening the index), opens `archive.db`, syncs each camera (errors are logged per camera and never abort the others), runs `enforce()` once, and logs one summary line per camera plus totals
- [ ] `stats`: prints the index stats table and free space on `clips_dir`
- [ ] Create `backend/catcam/archive/alerts.py`: after the run, post one ntfy message per due alert (`index.due_alerts(now, config.alert_after_hours)`, then `mark_alerted`), and one when the run itself fails, using `ntfy_topic` from the config's `settings` block or `NTFY_TOPIC`. On `ArchiveConfigError` only `NTFY_TOPIC` is available. Never import `catcam.state`.
- [ ] Logging uses the service's format (time, level, logger, message) so `journalctl -u catcam-archive` reads well
- [ ] Boundary test: in a subprocess, `import catcam.archive.__main__` leaves no `catcam.camera` or `catcam.state` in `sys.modules`
- [ ] Tests: `sync` with two fake nodes, one offline, exits 0 and syncs the other, `--dry-run` writes nothing, a missing `archive` block exits 2, and an alert fires once after `alert_after_hours` of failures (fake ntfy transport), not on every run

### Task 8: Production install on jupiter

**Files:**
- Create: `scripts/install-jupiter.sh`
- Modify: `Makefile` (`install-jupiter` and `update-jupiter` targets, `help` lines, `.PHONY`), `AGENTS.md` (a short "jupiter" section: role, data dir, users, commands; point to the spec), `README.md` (a short "jupiter" section)

- [ ] `scripts/install-jupiter.sh`, run with `sudo` from the dev checkout, idempotent, following `scripts/install-service.sh`'s style:
  - Accept the existing `catcam` system user (uid 996, home `/var/lib/catcam`, no login shell) and `/srv/catcam` (mode 750); create them only if missing. Don't add `michael` to the group.
  - Install uv to `/usr/local/bin` if it's missing there
  - Create `/opt/catcam` (`catcam:catcam`)
  - As `catcam`: generate a deploy key if there is none, clone the repo into `/opt/catcam` (print the public key and stop when the clone fails, like `setup-pi.sh`), write `/var/lib/catcam/.config/uv/uv.toml` with `python-preference = "only-managed"`, `uv python install 3.13`, `uv sync --python 3.13` in `/opt/catcam/backend` (builds numpy 1.26.4 from source the first time)
  - Write `/etc/systemd/system/catcam-archive.service` (oneshot, the hardened settings from the spec's Running on jupiter section, `WorkingDirectory=/opt/catcam/backend`, `ExecStart=/opt/catcam/backend/.venv/bin/python -m catcam.archive sync`) and `catcam-archive.timer` (`OnBootSec=5min`, `OnUnitActiveSec=10min`), then `daemon-reload` and `enable --now catcam-archive.timer`
  - Never touch `/srv/catcam` contents
- [ ] `make install-jupiter` runs it. `make update-jupiter` runs, as `catcam`, `git -C /opt/catcam pull --ff-only` and `uv sync` in `/opt/catcam/backend`, and re-runs the install script if it changed. No restart: the timer's next run picks up the code.
- [ ] Don't add jupiter to `DEPLOY_HOSTS` yet; that comes with phase 2's long-running service
- [ ] Docs: keep them short and point to the spec

### Task 9: First run on jupiter (manual)

- [ ] `make install-jupiter`, then `sudoedit /srv/catcam/config.json` with the `cameras` and `archive` blocks (see the spec's Configuration section). Until then the timer's runs exit 2, which is the Bad config rule working.
- [ ] `sudo -u catcam CATCAM_DATA_DIR=/srv/catcam /opt/catcam/backend/.venv/bin/python -m catcam.archive sync --dry-run` and check the counts and sizes look right (~30 GB to copy for venus and pi4cam, ~1,500 clips each, plus any older saved clips; the listing should take about 8 requests per camera)
- [ ] The same with `sync --camera venus --limit 5`, then check:
  - `ffprobe` (as `catcam`) on one archived `video.mp4` matches the node's copy in duration
  - `meta.json` and `detections.json` are present
  - `stats` shows 5 clips
  - `ls /srv/catcam` as `michael` is denied
- [ ] Watch the first timer-driven backfill with `journalctl -u catcam-archive -f`. Open a live view on one camera during it and confirm that camera's downloads pause within a clip or two.
- [ ] After the backfill, check that pi4cam's newest clips arrive within about 10 minutes of being recorded
- [ ] Stop the timer, kill a run mid-copy with `systemctl kill`, start it again, and check `stats` shows no duplicate or missing clip
- [ ] Point one camera's `url` at a wrong port, and check an ntfy alert arrives once after `alert_after_hours`, then put it back

## Later: moving clips to a data HDD

Mount the drive (ext4, `nofail` in `/etc/fstab`) at `/mnt/data`, create `/mnt/data/catcam/clips` owned `catcam:catcam` mode 750, stop the timer, `rsync -a /srv/catcam/clips/ /mnt/data/catcam/clips/` as root, set `archive.clips_dir` to the new path, add it to the unit's `ReadWritePaths`, raise `max_bytes`, and start the timer again. `config.json` and `archive.db` stay on the SSD.

## Verification

- `cd backend && uv run pytest -v` is fully green on the Mac and on jupiter (3.13 dev venv)
- Task 9's checks pass
- After 24 hours: `stats` holds steady at about 30 days of clips per active camera (new clips in, the oldest pruned), no Pi's logs show changed behavior, and `/status` on venus answers noticeably faster after Q1
