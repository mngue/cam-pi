# Recordings Archive Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** jupiter pulls every recording from every camera node over the tailnet into `/srv/catcam`, on a 10-minute systemd timer, without changing anything on the Pis.

**Architecture:** A new `catcam/archive/` package with a config loader, an httpx client for the existing node API, a SQLite index (`archive.db`), a per-camera sync, archive-side retention, and a `python -m catcam.archive` CLI. It reuses `catcam.config.store` for the camera list and never imports `catcam.camera` or `catcam.state`.

**Tech Stack:** Python 3.11+, httpx (sync client), SQLite, pytest with `httpx.MockTransport`, systemd.

Spec: `docs/superpowers/specs/2026-10-27-recordings-archive-design.md`

## Global Constraints

- All backend commands run from `backend/`: `uv run pytest -v`.
- **Never** write, delete or POST to a camera node. v1 only makes GET requests.
- Recordings and images are private footage. `.claude/settings.json` denies reading `*.mp4` and `*.jpg` files. Check copies with `ffprobe`, sizes and `meta.json`, never by opening the media.
- The node API returns offset-aware ISO timestamps and accepts them back as `before`/`after` (`catcam/recordings/timestamps.py`). Pass them through unchanged.
- `/recordings` returns `limit + 1` rows internally and exposes `has_more`. Page with `before=<oldest timestamp on this page>`.
- `/status` `mode` values are `CameraState` values: `"streaming"`, `"monitoring"`, `"recording"`.
- Frame files come from `detections.json` `frames[].thumbnail` (e.g. `00042.jpg`). Only frames that had detections exist, so fetch exactly those.
- Node URLs are tailnet names (`http://venus:8000`). jupiter is a tailnet device, so the allowlist admits it.
- Match the existing style: module docstrings, `logger = logging.getLogger(__name__)`, `from __future__ import annotations`.

---

### Task 0: jupiter prerequisites (manual, on jupiter)

- [ ] Install uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`
- [ ] Clone the repo to `~/dev/cam-pi` (the repo is private, so add jupiter's SSH key as a GitHub deploy key, the same way as `setup-pi`), then `git checkout docs/recordings-archive` or a branch made from it
- [ ] `cd backend && uv sync --dev && uv run pytest -q`. The existing suite should pass on x86. Investigate any failure before going on.
- [ ] Reachability: `curl -s http://venus:8000/status` and `curl -s 'http://pi4cam:8000/recordings?limit=1'` both return JSON, not 403
- [ ] `sudo mkdir -p /srv/catcam && sudo chown michael: /srv/catcam`

### Task 1: Archive config

**Files:**
- Create: `backend/catcam/archive/__init__.py`, `backend/catcam/archive/config.py`
- Test: `backend/tests/test_archive_config.py`

- [ ] `ArchiveConfig` frozen dataclass: `root: Path`, `max_bytes: int = 100 GiB`, `min_free_bytes: int = 20 GiB`, `analysis_grace_seconds: int = 900`, `page_size: int = 200`, and `root` defaulting to `/srv/catcam`
- [ ] `load_archive_config() -> tuple[ArchiveConfig, list[dict]]` reads `store.load(migrate=False)` and returns the `archive` block with defaults applied, plus `cameras`. It skips cameras with an empty `url`, since the archive has no local camera.
- [ ] Tests: defaults with no `archive` block, overrides, empty-url cameras dropped, and an unknown `archive` key ignored. Also test that a `store.save()` round trip keeps the `archive` block. That's covered by unknown-key passthrough, but assert it here because the archive depends on it.

### Task 2: Node client

**Files:**
- Create: `backend/catcam/archive/client.py`
- Test: `backend/tests/test_archive_client.py`

- [ ] `NodeClient(base_url: str, http: httpx.Client)` with:
  - `status() -> dict` (raises on error)
  - `iter_recordings(page_size) -> Iterator[dict]`, newest first, following `before` until `has_more` is false
  - `detections(recording_id) -> dict | None` (`None` on 404)
  - `download(path, dest: Path) -> bool`: streams to `dest.with_suffix(dest.suffix + ".part")`, `os.replace()`s it into place, and returns `False` on 404
- [ ] Build the default `httpx.Client` with `timeout=httpx.Timeout(10.0, read=60.0)` in one factory function so tests can inject `httpx.MockTransport`
- [ ] Add a fake node to `tests/helpers.py` (or `tests/archive_fakes.py`): an in-memory `{id: row}` plus file bytes behind a `MockTransport` handler that implements the five GET routes, `limit`/`before` paging, `has_more`, 404s and a settable `mode`. Every later task uses it.
- [ ] Tests: paging across 3 pages, a 404 download returns `False` and leaves no `.part` file, and `detections` returns `None` on 404

### Task 3: Archive index

**Files:**
- Create: `backend/catcam/archive/index.py`
- Test: `backend/tests/test_archive_index.py`

- [ ] `ArchiveIndex(db_path)` with the `archived` table from the spec and `WAL` journal mode, and the methods `get(camera_id, recording_id)`, `upsert(row)`, `update_flags(camera_id, recording_id, *, saved, analyzed, has_cat, has_human, last_seen_at)`, `unanalyzed(camera_id)`, `oldest_unsaved(limit)`, `delete(camera_id, recording_id)`, `total_bytes()` and `stats()` (per camera: count, bytes, oldest, newest)
- [ ] Tests: upsert is idempotent, `oldest_unsaved` orders by timestamp across cameras and excludes saved clips, and `stats` totals are right

### Task 4: Sync one camera

**Files:**
- Create: `backend/catcam/archive/sync.py`
- Test: `backend/tests/test_archive_sync.py`

- [ ] `sync_camera(camera, client, index, config, *, now, dry_run=False, limit=None) -> SyncResult` (copied, skipped, refreshed and bytes counts), following steps 1–5 in the spec's `sync.py` section:
  - On startup, delete any `<root>/<camera_id>/*.tmp/` left behind
  - Build each clip in `<id>.tmp/`: video, then thumbnail (a 404 is fine), then detections and frames if analyzed, then `meta.json`. `os.replace()` the directory into place, then `index.upsert`.
  - Check free space before each clip. Below `min_free_bytes`, raise a `DiskLow` that the caller handles.
  - Re-check `status()` every 20 clips and stop this camera if the mode is `streaming`
  - `limit` caps how many clips are copied, for the first manual runs
- [ ] `refresh_analysis`: for index rows with `analyzed = 0` that the node now lists as analyzed, fetch `detections.json` and the frames into the existing directory, rewrite `meta.json` and update the row
- [ ] Saved and analyzed flags plus `last_seen_at` update from the listing for every clip the node still lists
- [ ] Tests (fake node + `tmp_path`), one per bullet in the spec's Testing section that concerns sync: young unanalyzed clips skipped, an old one copied, a later analysis refresh, killed-copy recovery, a 404 mid-run, streaming pauses, offline returns cleanly, the saved mirror then freeze, oldest-first order, `limit`, `dry_run` writes nothing, and the `DiskLow` stop

### Task 5: Retention

**Files:**
- Create: `backend/catcam/archive/retention.py`
- Test: `backend/tests/test_archive_retention.py`

- [ ] `enforce(index, config, *, disk_free=shutil.disk_usage) -> int` (bytes freed) deletes the oldest unsaved clips across all cameras, directory first and then the index row, until `total_bytes() <= max_bytes` and free ≥ `min_free_bytes`. If only saved clips remain, it logs a warning, the same way as `_free_disk_space`.
- [ ] Inject `disk_free` so tests don't depend on the real disk
- [ ] Tests: over the cap deletes the oldest first across two cameras, saved clips are never deleted, the warning fires when only saved clips remain, and under the cap is a no-op

### Task 6: CLI

**Files:**
- Create: `backend/catcam/archive/__main__.py`
- Test: `backend/tests/test_archive_cli.py`

- [ ] `sync [--camera ID] [--limit N] [--dry-run]`: loads the config, opens the index at `<root>/archive.db`, syncs each camera (errors are logged per camera and never abort the others), runs `enforce()` once, and logs one summary line per camera plus totals
- [ ] `stats`: prints the index stats table and disk free
- [ ] Logging uses the same format the service uses (`--log-format text` style: time, level, logger, message) so `journalctl -u catcam-archive` reads well
- [ ] Add a boundary test to `tests/test_package_boundaries.py`: in a subprocess, `import catcam.archive.__main__` leaves no `catcam.camera` or `catcam.state` in `sys.modules`
- [ ] Tests: `sync` with two fake nodes, one offline, exits 0 and syncs the other, and `--dry-run` writes nothing

### Task 7: systemd units and Makefile

**Files:**
- Create: `scripts/install-archive.sh`
- Modify: `Makefile` (`install-archive` target, `help` line, `.PHONY`)
- Modify: `AGENTS.md` (new "Archive node" section: what it is, the config block, layout, commands), `README.md` (short "Archive on jupiter" section)

- [ ] `scripts/install-archive.sh`, idempotent: `uv sync`, creates `root` if missing, writes `/etc/systemd/system/catcam-archive.{service,timer}` (as described in the spec's Install section, plus `Environment=PATH=...` so systemd finds `uv`), runs `daemon-reload` and `enable --now catcam-archive.timer`. Follow `scripts/install-service.sh`'s style.
- [ ] `make install-archive` runs it. Don't add jupiter to `DEPLOY_HOSTS`.
- [ ] Docs: keep them short. Point to the spec for the details.

### Task 8: First run on jupiter (manual)

- [ ] Add the `cameras` and `archive` blocks to `backend/config.json` on jupiter (see the spec's Configuration section)
- [ ] `uv run python -m catcam.archive sync --dry-run` and check the counts and sizes look right (~165 GB to copy if officepi is still off)
- [ ] `uv run python -m catcam.archive sync --camera venus --limit 5` and check the result:
  - `ffprobe` on one archived `video.mp4` matches the node's copy in duration
  - `meta.json` and `detections.json` are present
  - `stats` shows 5 clips
- [ ] Because the default `max_bytes` is 100 GB and venus alone is 132 GB, pick a cap now. Either keep 100 GB, which drops venus's oldest clips but keeps its saved ones, or raise it to about 150 GB, which leaves about 30 GB free on the SSD. Set it in `config.json` before the backfill.
- [ ] `make install-archive`, then watch the first backfill with `journalctl -u catcam-archive -f`. Open a live view on one camera during it and confirm that camera's downloads pause.
- [ ] After the backfill, check that pi4cam's newest clips arrive within about 10 minutes of being recorded

## Later: moving to a data HDD

Mount the drive (ext4, `nofail` in `/etc/fstab`), stop the timer, `rsync -a /srv/catcam/ /mnt/archive/catcam/`, point `archive.root` at the new path, raise `max_bytes`, and start the timer again. `archive.db` moves with the files.

## Verification

- `cd backend && uv run pytest -v` is fully green on both the Mac and jupiter
- Task 8's checks pass
- After 24 hours: `stats` grows by about 50 clips per active camera, and no Pi's logs show changed behavior
