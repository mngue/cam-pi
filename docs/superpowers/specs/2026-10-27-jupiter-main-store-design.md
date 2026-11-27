# jupiter as the main store

Date: 2026-10-27

## Problem

Each camera Pi keeps its recordings on its own disk and deletes the oldest unsaved clip whenever free
space drops below 1 GB, or once a clip is older than `retention_days` (`_free_disk_space` in
`state/machine.py`). On 2026-10-21:

| Node     | Recordings | Clips  | Oldest     | Disk                         |
| -------- | ---------- | ------ | ---------- | ---------------------------- |
| venus    | 132 GB     | 12,834 | 2026-02-20 | 459 GB drive, 32% used       |
| pi4cam   | 32 GB      | 4,004  | 2026-04-13 | 57 GB SD card, **99% full**  |
| officepi | ?          | ?      | ?          | powered off                  |

pi4cam is pinned at the low-disk threshold, so it deletes a clip for every one it records, and by late
October venus had started deleting too (12,834 clips on the 21st, 11,945 on the 29th). The first
backfill measured the real rates, far above the 50-a-day guess this started from: **venus ~450 clips
and 4.6 GB a day, pi4cam ~300 and 2.7 GB** (clips are 7 to 13 MB). History is lost on any node whose
disk is small, and nothing outlives a dead SD card.

Every cross-camera view is also N requests today. The dashboard asks each node for its newest clip and
its newest cat clip, and anything like per-cat stats would have to fan out the same way.

jupiter (OptiPlex, i5-6500, 16 GB RAM, x86-64 Ubuntu 22.04, always on, on the tailnet at `jupiter`) has
the disk, CPU and uptime the Pis lack. It has a 218 GB SSD with 180 GB free and no data drive yet. It is
also the home server (Pi-hole now, Plex later) and a dev box where Claude sessions run unattended.

## Goal

jupiter becomes the main store and the UI for every camera. The Pis shrink to capture, motion
detection, encoding and a local buffer.

The end state, reached in four phases:

| Phase | What changes | Pis change? |
| --- | --- | --- |
| 1. Pull archive | jupiter copies the last 30 days of clips (plus every saved clip) from each node's existing API into its own index | No, read-only |
| 2. Server mode | jupiter runs the UI from its own index and relays live MJPEG from the Pis | No |
| 3. Detection on jupiter | jupiter analyzes clips; Pis turn `inference_enabled` off | Setting only |
| 4. Push | Pis upload each finished clip and delete it once jupiter confirms, keeping a local buffer. The Pi recordings UI and detection code go | Yes |

Phase 1 is fully designed below and has a task plan. Phases 2–4 are outlines, to be specced when phase 1
has run for a while. Phase 1's index is designed as phase 2's real database, not a side cache.

Older unsaved history isn't worth keeping: detection and stats only need recent footage, and anything
worth keeping is saved in the UI. So jupiter keeps a rolling 30-day window plus saved clips forever.

## Data on jupiter

`CATCAM_DATA_DIR` points the archive at one directory; in phase 1 only `catcam/archive/` reads it (phase 2
teaches the whole app, see Quick wins and shared groundwork). On jupiter that is `/srv/catcam`:

```
/srv/catcam/                 catcam:catcam, mode 750
  config.json                mode 600, written by catcam.config.store
  archive.db                 the index (+ -wal, -shm)
  archive.lock               flock held by a running sync
  alert-state.json           last alert time per run-level cause
  archive.env                NTFY_TOPIC=… for the unit, so a bad config can still alert
  clips/<camera_id>/<recording_id>/
    video.mp4
    thumbnail_sm.jpg
    detections.json          once analyzed
    frames/<name>.jpg        once analyzed, only frames with detections
    meta.json                the node's row plus camera_id and archived_at
  models/                    phase 3
```

`clips/` is `archive.clips_dir` and is the only part that moves to the data HDD later
(`/mnt/data/catcam/clips`). `config.json` and `archive.db` stay on the SSD.

## Phase 1: pull archive

### Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Transport | HTTP GET against each node's existing API (`/status`, `/recordings`, `/recordings/{id}`, `/thumbnail`, `/detections`, `/frames/{name}`) | No change on the Pis and no SSH keys from jupiter to every Pi. jupiter is a tailnet device, so `IPAllowlistMiddleware` already admits it. The API only lists finished clips (`insert_recording` runs after the faststart remux), so the archive never sees a half-written MP4. |
| Pi side | Read-only. Phase 1 never deletes, saves or changes anything on a Pi | The Pi's cleanup keeps working as it does today. The archive only has to pull clips before they're deleted. |
| Code location | New `backend/catcam/archive/` package in this repo | Reuses `config/store.py`, the timestamp helpers, httpx and the test helpers. It must not import `catcam.camera` or `catcam.state`, so it runs on x86 with no picamera2. `catcam.config.store` and `catcam.recordings.timestamps` already import only the standard library. |
| Camera list | jupiter's own `config.json` `cameras` block (the hub format: `id`, `name`, `url`) | Same registry the hub uses, so phase 2 needs no new config. |
| Archive settings | A new top-level `archive` block in the same `config.json` | `store.py` preserves unknown top-level keys, so the Settings modal can't wipe it. |
| Bad config | The archive opens `config.json` itself with `json.load` and refuses to run (exit 2) if the file is missing, corrupt, or has no `archive` dict | `store.load()` never raises and degrades a broken file to defaults; it belongs to the Pi app and phase 1 leaves it alone. For the archive, silently using defaults could mean no cameras, or a smaller cap that deletes real clips. |
| Pi code | Phase 1 adds `catcam/archive/` and nothing else the Pis run. The `CATCAM_DATA_DIR` refactor of `store.py` and the state machine is phase 2 work | A `make deploy` during phase 1 must ship no behavior change to a camera. Q1 and Q2 are optional Pi deploys the user schedules. |
| One run at a time | `sync` holds an exclusive `flock` on `archive.lock`; a second run exits 0 with a log line | systemd prevents two timer runs, but not a manual run beside a timer run. Both start by deleting `.tmp/` folders, so overlap would corrupt the other's clip in progress. |
| Window | Copy only clips newer than `max_age_days`, plus saved clips of any age. One setting for all cameras. **Set to 14 on jupiter**: at the real rates 30 days of two cameras is ~220 GB, more than the SSD | 14 days is ~65 GB for venus and ~37 GB for pi4cam, ~100 GB together. The 30-day default stays in code for the HDD. Nothing inside the window is at risk on any Pi: both keep more than 14 days. |
| Order | Cameras one after another, newest clip first within each | With the window, no Pi is about to delete an in-window clip (pi4cam's oldest date from April), so there is nothing to rescue first. Newest-first makes the archive useful immediately and doesn't spend the first backfill on clips that age out within days. A long venus run can't starve pi4cam, so threads buy nothing. |
| Listing | Page the node's listing newest-first only until clips fall outside the window, plus one `?saved=true` listing for older saved clips | About 8 requests per camera per run instead of ~65 for all 12.8k venus rows. The cost: an old saved clip unsaved on the Pi stays saved on jupiter. |
| Unanalyzed clips | Skip a clip that isn't `analyzed` until it's 15 minutes old (`analysis_grace_seconds`), then copy it anyway. When a later listing shows it analyzed, fetch the detections, frames and thumbnail then | Analysis usually finishes within a minute or two. Waiting avoids copying a clip twice, and the cap covers nodes with inference off. The thumbnail is refetched because analysis promotes a better frame before it sets `analyzed`. |
| Saved flag | Mirror the Pi's flag while the Pi still lists the clip, then freeze it | The user saves and unsaves in the existing UI. Once the Pi deletes a clip, its last known flag stays. |
| Live view | Pause a camera's downloads while its `/status` `viewer_count` is above 0. Re-check before a clip once 15 s have passed since the last check | A Pi 4's MJPEG stream already needs ~30 Mbit/s. `mode` isn't enough: it reads `recording` while someone watches a motion clip being recorded. Not every clip, because each `/status` loads every recording row on the node (see Quick wins). |
| Download check | Compare bytes written to `Content-Length` | The listing's `size` is the whole recording directory (`storage.directory_size`), not the video, so it can't verify a download. |
| Ordering key | An epoch `ts` integer parsed from the offset-aware timestamp | Text order is wrong across the DST fall-back hour (`01:30-04:00` sorts after `01:15-05:00` but happened first), and an integer compares cleanly across cameras. |
| Retention | Prune unsaved clips older than `max_age_days`. Then prune the oldest unsaved clips across cameras while total size exceeds `max_bytes` (default 100 GB) or free space on the clips disk is below `min_free_bytes` (default 20 GB). Saved clips are never pruned. If free space is low by more than every unsaved clip adds up to, prune nothing and warn: something else is filling the disk | On jupiter today the 14-day set is ~101 GB, so the size cap and the age rule decide within a day of each other and the archive hovers at the cap: effectively "the newest ~13 days that fit", a deliberate choice until the HDD. The free-space guard exists so Plex or logs filling the shared SSD can never empty the archive. |
| Crash safety | Retention writes the tombstone before deleting the directory. At the start of each run, any clip directory with no index row is re-indexed from its `meta.json` if it has one (written last, so it marks a complete clip), otherwise deleted. Files added to an existing clip (analysis refresh) go through `.part` + `os.replace()` | A kill between rename and index write would otherwise leave a directory that blocks the next copy of that clip, and a kill between delete and prune would leave a row phase 2 serves as a 404. |
| Sync health | A `sync_state` row per camera (`last_success_at`, `last_error`, `failing_since`, `consecutive_failures`), shown by `stats`. Every run records a success or a failure per camera (a disk-low stop is a failure); a viewer pause records nothing. Alerts go only to cameras still in `config.json`. An ntfy alert through the configured `ntfy_topic` when a camera hasn't synced for `alert_after_hours` (6) or a run exits with an error, at most once a day per cause. Run-level alert times live in `alert-state.json` beside the index, since a bad config means the index is never opened | A broken config or a dead node otherwise fails quietly every 10 minutes for days, or alerts every 10 minutes. Phase 2's UI can show the same rows. |
| Tombstones | Pruning moves the row from `recordings` to a `pruned` table. Sync never copies a pruned clip again unless the node now lists it as saved | venus keeps clips for months, so without a tombstone a size-pruned clip it still lists would be downloaded again every run. A separate table keeps `recordings` to live clips only, so its indexes and listings never skip tombstones. |
| Schedule | systemd timer every 10 minutes running a oneshot `python -m catcam.archive sync` | systemd won't start a oneshot that is still running, so a long first backfill can't overlap itself. A oneshot also picks up new code on its next run with no restart. |
| Offline nodes | Log and skip a node whose `/status` fails, then catch up on a later run | officepi is off for days at a time. |

### Configuration

`/srv/catcam/config.json` on jupiter:

```json
{
  "cameras": [
    { "id": "venus", "name": "Venus", "url": "http://venus:8000" },
    { "id": "pi4cam", "name": "Pi4 Cam", "url": "http://pi4cam:8000" },
    { "id": "officepi", "name": "Office", "url": "http://officepi:8000" }
  ],
  "archive": {
    "alert_after_hours": 6,
    "clips_dir": "/srv/catcam/clips",
    "max_age_days": 14,
    "max_bytes": 107374182400,
    "min_free_bytes": 21474836480,
    "analysis_grace_seconds": 900,
    "page_size": 200
  },
  "settings": {}
}
```

The `archive` block is required (see Bad config), but every key in it is optional and the defaults are
the values above, with `clips_dir` defaulting to `$CATCAM_DATA_DIR/clips`. `{}` is enough. `archive.db`
always lives at `$CATCAM_DATA_DIR/archive.db`.

### Index schema

`archive.db` is the database phase 2 serves the UI from, so it is shaped for listing across cameras, not
just for sync bookkeeping:

```sql
CREATE TABLE IF NOT EXISTS recordings (
  camera_id     TEXT NOT NULL,
  id            TEXT NOT NULL,     -- Pi-local YYYY-MM-DD_HH-MM-SS, unique per camera
  ts            INTEGER NOT NULL,  -- UTC epoch seconds: the sort key
  timestamp     TEXT NOT NULL,     -- as the node API returned it (offset-aware ISO), for display
  size          INTEGER NOT NULL,  -- bytes of this clip's directory on jupiter
  analyzed      INTEGER NOT NULL,
  has_cat       INTEGER NOT NULL,
  has_human     INTEGER NOT NULL,
  saved         INTEGER NOT NULL,
  archived_at   TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,     -- last run the node still listed it
  PRIMARY KEY (camera_id, id)
);
CREATE INDEX IF NOT EXISTS rec_ts      ON recordings(ts, camera_id, id);
CREATE INDEX IF NOT EXISTS rec_cam_ts  ON recordings(camera_id, ts, id);
CREATE INDEX IF NOT EXISTS rec_cat_ts  ON recordings(ts, camera_id, id) WHERE has_cat = 1;
CREATE INDEX IF NOT EXISTS rec_cam_cat ON recordings(camera_id, ts, id) WHERE has_cat = 1;
CREATE INDEX IF NOT EXISTS rec_saved   ON recordings(ts, camera_id, id) WHERE saved = 1;

CREATE TABLE IF NOT EXISTS sync_state (
  camera_id             TEXT PRIMARY KEY,
  last_success_at       TEXT,
  last_error            TEXT,
  last_error_at         TEXT,
  failing_since         TEXT,            -- first failure of the current streak; alerts measure from here
  consecutive_failures  INTEGER NOT NULL DEFAULT 0,
  last_alert_at         TEXT
);

CREATE TABLE IF NOT EXISTS pruned (
  camera_id  TEXT NOT NULL,
  id         TEXT NOT NULL,
  ts         INTEGER NOT NULL,
  reason     TEXT NOT NULL,        -- 'age' or 'size'
  pruned_at  TEXT NOT NULL,
  PRIMARY KEY (camera_id, id)
);
```

- **Paging is keyset on `(ts, camera_id, id)`.** `WHERE (ts, camera_id, id) < (?, ?, ?) ORDER BY ts DESC,
  camera_id DESC, id DESC LIMIT n + 1`. Paging on `ts` alone would drop clips when two cameras record in
  the same second. The API hands the frontend an opaque cursor (base64url of the three values), never a
  timestamp.
- **Every index column is ascending, and the per-camera indexes end in `id`.** SQLite walks them
  backwards for `DESC` order. A `ts DESC` index with an ascending tiebreak made SQLite add a temp
  B-tree sort, and so did `(camera_id, ts)` without `id`: the `ORDER BY ... id DESC` tiebreak needs the
  index to cover it. `test_page_shapes_use_an_index_without_a_temp_sort` guards every page shape.
- **Measured on jupiter** with 500k synthetic rows over three cameras (SQLite 3.49): a 21-row page took
  ~0.03 ms for all cameras, cat-only, or one camera, each a covering-index search. The same query against
  a `ts DESC` index took 27 ms. "Newest cat clip per camera" through `rec_cam_cat` took 0.005 ms, which
  replaces the dashboard's per-node `/recordings?subject=cat&limit=1` fan-out.
- **Detections stay in `detections.json` files in phase 1.** Phase 3 moves them into tables when jupiter
  runs detection itself.
- The index can be rebuilt from the `meta.json` files.

### SQLite rules

SQLite stays the database on jupiter: one machine owns it, only jupiter's own processes open it (the
Pis go through the API), and three cameras make ~55k rows a year.

- **Local disk only.** SSD or a locally mounted HDD, never NFS or SMB. If clips ever move to a NAS, the
  `.db` stays local.
- **Short write transactions, and `PRAGMA busy_timeout = 5000` on every connection.** Downloads and
  inference happen first; the row is written in one quick transaction afterwards. WAL lets the phase 2
  web app read while the timer writes.
- **Backups with `sqlite3 archive.db ".backup <dest>"` or `VACUUM INTO`.** Copying the file while it's
  open can tear across the `-wal` file.
- **Migrations by `PRAGMA user_version`**: numbered steps, each run once, instead of the column probing
  in `repository._migrate()`.
- **Reconsider** only if something on another machine must write the database directly (it shouldn't;
  that's what the API is for), or phase 4 stats outgrow `GROUP BY`. Even then, DuckDB over the SQLite
  file comes before a Postgres migration.

### `backend/catcam/archive/`

- `config.py`: `ArchiveConfig` dataclass and `load_archive_config()`, which reads `store.load(migrate=False)`,
  applies the defaults, and raises `ArchiveConfigError` per Bad config. Cameras with an empty `url` are
  dropped.
- `client.py`: `NodeClient(base_url, http: httpx.Client)`, a thin wrapper around the node API:
  `status()`, `iter_recordings()` (pages `/recordings?limit=page_size&before=<last timestamp>` until
  `has_more` is false, newest first; query values go through httpx `params=` so a `+HH:MM` offset is
  escaped), `detections(id)` (`None` on 404), and `download(path, dest)`, which streams to `dest.part`,
  checks the byte count against `Content-Length` and `os.replace()`s it into place. The `before`
  paging is safe on a node because its IDs and timestamps are unique to the second. Takes an injected
  `httpx.Client` so tests can use `httpx.MockTransport`.
- `index.py`: `ArchiveIndex` over `archive.db` with the schema above, WAL, `busy_timeout` and
  `user_version` migrations, plus `page()` implementing the keyset query so phase 2 inherits a tested
  listing.
- `sync.py`: `sync_camera(camera, client, index, config, now)` and `sync_all()`. Per camera:
  0. Reconcile `<clips_dir>/<camera_id>/`: delete leftover `*.tmp/`, and for each clip directory with
     no index row, re-index it from `meta.json` or delete it (see Crash safety).
  1. `status()`. On error, record it in `sync_state` and return. If `viewer_count` is above 0, log and return without
     downloading.
  2. List the node's recordings newest-first until they fall outside the window, plus `?saved=true`,
     then update `saved` and `last_seen_at` for clips already in the index. `analyzed`, `has_cat` and
     `has_human` are never mirrored from the listing: in the index they mean "this directory holds the
     detections", and only the analysis refresh may set them. Mirroring them would hide a clip whose
     detections still need fetching from every later run (a review found exactly that).
  3. For indexed clips that are now analyzed but weren't when copied, fetch `detections.json`, its
     frames, and `thumbnail_sm.jpg` again.
  4. Copy new clips newest first. Skip clips in `pruned` (unless the node now lists them as saved),
     unsaved clips older than `max_age_days`, and unanalyzed clips younger than
     `analysis_grace_seconds`. Each clip is built in `<id>.tmp/` and renamed into place when complete,
     then written to the index. A leftover `.tmp/` from a killed run is deleted and redone.
  5. Before each clip, re-check `status()` if 15 seconds have passed since the last check.
  6. Record success in `sync_state`.
- `retention.py`: `enforce(index, config, now)` runs once after all cameras sync. It prunes unsaved clips
  older than `max_age_days`, then the oldest unsaved clips across all cameras (by `ts`) until total size
  ≤ `max_bytes` and free space ≥ `min_free_bytes`. Pruning moves the row to `pruned` first, then deletes the
  directory; a directory left behind by a kill is cleaned up by the next run's reconcile. If only saved clips remain, it logs a warning and stops, like
  `_free_disk_space`.
- `alerts.py`: after the run, checks `sync_state` and the run's own exit status and posts to ntfy per
  Sync health, using `catcam.state.notifications`' message format but not importing `catcam.state`.
- `__main__.py`: `python -m catcam.archive sync [--camera ID] [--limit N] [--dry-run]` and
  `python -m catcam.archive stats` (clips and bytes per camera, oldest and newest, last success and
  error per camera, disk free). `--dry-run`
  lists what would be copied and pruned, with sizes, and touches nothing.

### Files per clip

| File | Source | When |
| --- | --- | --- |
| `video.mp4` | `GET /recordings/{id}` | Always |
| `thumbnail_sm.jpg` | `GET /recordings/{id}/thumbnail` (a 404 is fine) | Always, and again once analyzed |
| `detections.json` | `GET /recordings/{id}/detections` | Once the clip is analyzed |
| `frames/<name>.jpg` | `GET /recordings/{id}/frames/<thumbnail>` for each frame in `detections.json` | Once the clip is analyzed |
| `meta.json` | The `/recordings` row plus `camera_id` and `archived_at` | Always, rewritten when flags change |

The full-size `thumbnail.jpg` isn't exposed by the API and isn't copied. Clips that predate small
thumbnails get the node's full-frame fallback saved as `thumbnail_sm.jpg`; phase 2 can shrink those with
`write_small_thumbnail()` if it matters.

### Error handling

- **The run is killed between steps.** The next run's reconcile re-indexes complete clip directories
  from `meta.json` and deletes incomplete ones; a pruned row whose directory survived is deleted then.
- **A node's JSON is malformed** (a null timestamp, a frame named `..`, a non-dict row). The row or
  clip is skipped with a warning; frame names must match `NNNNN.jpg`. Nothing a node sends can abort
  the run for the other cameras: every exception in one camera's sync is recorded as that camera's
  failure.
- **A node goes away mid-download.** The `.part` and `.tmp/` are left behind and the camera is skipped.
  The next run deletes the `.tmp/` and starts that clip again. Clips are small, so there's no ranged
  resume.
- **The Pi deletes a clip between the listing and the download (404).** Skip it and log at info.
- **A short download.** The `.part` is removed and the clip is retried next run.
- **The clips disk fills up mid-run.** Check free space before each clip. Below `min_free_bytes`, run
  retention once. If it's still low, stop the run.
- **A broken or missing config.** Exit 2 before opening the index, so retention never runs on defaults.
  The alert still goes out if `ntfy_topic` is readable from the environment (`NTFY_TOPIC`), since the
  config that would name it is the thing that's broken.

### Testing

All tests are offline, using `httpx.MockTransport` for a fake node and `tmp_path` for the data dir:

- Pagination follows the `before` cursor until `has_more` is false, including a `+01:00` offset.
- An unanalyzed young clip is skipped. An unanalyzed clip past the grace period is copied, and its
  detections and new thumbnail arrive on a later run once it's analyzed.
- A killed copy leaves no index row, and the next run cleans up `.tmp/` and completes the clip.
- A clip directory with `meta.json` but no row is re-indexed without a download; one without
  `meta.json` is deleted and copied again. A tombstoned clip whose directory survived is deleted.
- Listing stops at the window edge and still finds an old saved clip through `?saved=true`.
- Clips are copied newest first.
- `sync_state` records success and failure per camera, and an alert fires once after
  `alert_after_hours` without success, not on every run.
- A 404 on a listed clip is skipped and doesn't end the run. A download shorter than its
  `Content-Length` leaves no file.
- Clips older than `max_age_days` aren't copied unless saved. A pruned clip the node still lists isn't
  copied again unless it has since been saved.
- A missing `config.json` or one with no `archive` block exits 2 and touches nothing.
- An offline node and a node with a viewer (including while it's recording) copy nothing, and the other
  cameras still sync.
- The saved flag mirrors while the node lists the clip and freezes once it doesn't.
- Retention prunes unsaved clips past `max_age_days`, then the oldest by `ts` across cameras when over
  the size limits, never saved ones, and stops with a warning when only saved clips remain.
- `page()` returns every row exactly once across pages when two cameras share a second, orders a pair
  either side of a DST fall-back correctly, and its `EXPLAIN QUERY PLAN` uses an index with no temp
  B-tree.
- `--dry-run` writes nothing.
- Importing `catcam.archive` doesn't import `catcam.camera` or `catcam.state`.

## Phase 2: server mode (outline)

- **A separate app entry point**, `catcam.server.app:app`, that builds a FastAPI app from the archive
  index, the allowlist middleware and the static frontend, and never imports `catcam.camera` or
  `catcam.state`. Making the Pi app conditional would drag the state machine onto x86.
- **Listing across cameras** through `ArchiveIndex.page()`: `GET /api/recordings?camera=&subject=&saved=&cursor=`
  returning `{recordings, next_cursor}`, and media under `/api/cameras/{camera_id}/recordings/{id}/...`
  with the same immutable caching as the node routes.
- **Node-only endpoints are relayed**, so the browser only talks to jupiter: `/stream`, `/snapshot`,
  `/status`, `/settings`, `/recordings/start` under `/api/cameras/{camera_id}/`. The MJPEG relay is one
  upstream connection per browser viewer, never a shared fan-out, so the Pi's `viewer_count` stays the
  real number of viewers and phase 1's download pause still works. The Pi sees jupiter's tailnet
  address, which its allowlist admits; jupiter runs the same allowlist, so this doesn't widen access.
- **Saving** writes jupiter's `saved` flag and forwards it to the node while the node still has the clip,
  so the Pi's cleanup keeps skipping it.
- **The frontend** gets one API base (jupiter) instead of a `baseUrl` per camera; the dashboard's
  newest-clip and last-cat queries become one request each.
- **Runs on port 8100** as a long-running `catcam-server.service` (see Running on jupiter). From here
  jupiter has something to restart on update, so it becomes a `make deploy` host.

Open questions: whether phase 2 removes the Pi-served UI or keeps it as a fallback when jupiter is down,
and whether settings are relayed or edited on the node directly.

## Phase 3: detection on jupiter (outline)

- An analyzer over archive clips reusing `catcam.monitoring.detection` and `catcam.recordings.thumbnails`
  (ranking, `write_small_thumbnail()`), writing detections into `archive.db` tables shaped like the Pi's
  `detection_frames` and `detections` plus `camera_id`, then promoting `thumbnail_sm.jpg`.
- Runs after sync copies a clip, under the `catcam` unit's CPU limits so it yields to Plex. The i5-6500
  runs YOLO11n at 640 several times faster than a Pi 4's CPU; a bigger model, or OpenVINO on the iGPU
  (`/dev/dri`), is the v3 upgrade.
- Pis set `inference_enabled` off, and jupiter's `analysis_grace_seconds` drops to 0 since nodes no
  longer analyze.
- Motion notifications stay on the Pi (fast, and they work when jupiter is down). "Cat detected"
  notifications can come from jupiter after analysis.

## Phase 4: Pis push (outline)

> Built as `2026-10-29-jupiter-push-design.md` (with `2026-10-29-headless-pis-design.md`), which
> differs from this outline in two ways: the pull is deleted rather than kept as a reconciliation
> (one writer, so a deleted clip never comes back), and the Pi is identified by its tailnet
> address, not a token. This outline is kept as written.

- After a clip is finalized, the Pi queues it and uploads oldest first to jupiter
  (`PUT /api/ingest/{camera_id}/{id}` with a SHA-256 header). jupiter writes to a temp path, verifies,
  indexes, and answers 201. The Pi records `uploaded_at` and deletes local clips beyond its buffer
  (e.g. the last few GB or days), never one that hasn't been confirmed.
- The Pi pauses uploads while it has a viewer, a local check instead of polling `/status`.
- Ingest must be narrower than the tailnet allowlist, since any tailnet device could otherwise inject
  clips: a per-node token or a check against the camera registry's addresses.
- Phase 1's pull stays as a periodic reconciliation for anything a Pi failed to push.
- With jupiter owning saved flags and retention, the Pi's cleanup only protects its buffer, and the Pi's
  recordings UI, analyzer and recordings index can go.

## Quick wins and shared groundwork

Independent of the phases, and worth doing first:

- **`CATCAM_DATA_DIR` for the whole app (phase 2).** Today `config.json` (and the legacy `settings.json`/`cameras.json`) hang off
  `store.BACKEND_DIR`, `recordings/` is relative to the working directory
  (`CameraStateMachine(recordings_dir="recordings")`), `recordings.db` sits next to it, and `models/` is
  next to the code (`detection.MODELS_DIR`). One env var, defaulting to `backend/`, moves all of them,
  so the Pis are unchanged and jupiter's data lives outside any checkout. Mount or own the directory,
  never `config.json` on its own: `store` saves by renaming a temp file over it, which fails on a
  single-file mount.
- **`recording_count` loads every row.** `/status` (`api/routes/status.py`) and the resource sampler
  (`state/machine.py`) compute it as `len(get_recordings())`. Measured on jupiter: 39 ms at 13k rows
  (venus today, several times slower on a Pi 4) and 1.7 s at 500k, against 0.02 ms and 11 ms for
  `SELECT COUNT(*)`. The live view polls `/status` every 2 s. The frontend never reads the field, but
  `resource_samples` stores it, so keep it and count in SQL.
- **The recordings list refetches every loaded page.** `useRecordings` is a `useInfiniteQuery` with
  `refetchInterval: 30_000`, and TanStack refetches all loaded pages in order. Ten pages scrolled means
  ten requests every 30 s. Poll only the newest page and merge it into the cache by id, so new clips and
  analysis flips on recent clips still show up.

## Running on jupiter

jupiter is both the home server and a dev box, so the live service never runs from the checkout Claude
edits, and never reads data a dev process can reach.

| | Service | Dev |
| --- | --- | --- |
| User | `catcam` system user, home `/var/lib/catcam` | `michael` |
| Code | `/opt/catcam`, on `main` | `~/dev/cam-pi`, any branch |
| Data | `/srv/catcam` (`CATCAM_DATA_DIR`), clips later on `/mnt/data/catcam` | Repo-local defaults under `backend/` |
| Port | 8100 (phase 2) | 8000 and 3000 (`make dev`) |
| Python | uv-managed 3.13 under `/var/lib/catcam` | `.venv` on uv-managed 3.13 under `~/.local/share/uv` |

- **Existing state.** The `catcam` system user (home `/var/lib/catcam`, no login shell) and
  `/srv/catcam` (`catcam:catcam`, mode 750) already exist. The install script accepts them as they are.
- **Native, not Docker.** jupiter already has uv, Node and pnpm for development, uv isolates the Python
  dependencies, and the allowlist would need `network_mode: host` in a container anyway.
- **Port 8100**, because `make dev` and the dev frontend's hardcoded `http://<host>:8000` API base own
  8000. jupiter's firewall (`scripts/firewall.sh` in `~/homeserver`) lets the LAN reach only DNS, the
  Pi-hole admin and SSH, so 8100 is tailnet-only, matching the allowlist. A LAN device without
  Tailscale can't open the phase 2 UI.
- **Footage is unreadable to dev processes.** `/srv/catcam` is `catcam:catcam` mode 750 and `michael`
  is not in the group. The repo's `.claude/settings.json` deny rules only cover in-repo paths
  (`backend/recordings/**`, media extensions), so outside the repo the OS has to enforce it. Inspect
  metadata through the API; edit `config.json` with `sudoedit`.
- **Python: uv-managed only, never the system interpreter.** Ubuntu's `/usr/bin/python3` (3.10) is too
  old and is never used, and neither is Homebrew's. Both users set `python-preference = "only-managed"`
  in their uv config (`~/.config/uv/uv.toml`, and `/var/lib/catcam/.config/uv/uv.toml` for `catcam`), so
  uv can only pick a Python it installed itself. Both run 3.13 to match the Pis. numpy 1.26.4 has no 3.13
  wheel, so the first `uv sync` builds it from source once (the dev venv already has). The Pis are the
  one place the system Python is required: picamera2 and libcamera only exist as Raspberry Pi OS
  packages built for it.
- **Hardened units.** Every `catcam-*` unit sets `User=catcam`, `Environment=CATCAM_DATA_DIR=/srv/catcam`,
  `ProtectSystem=strict`, `ProtectHome=yes`, `ReadWritePaths=/srv/catcam` (plus the HDD path later),
  `PrivateTmp=yes`, `NoNewPrivileges=yes` and a `MemoryMax`. Sync, and later analysis, add `Nice=10`,
  `CPUWeight=50` and `IOSchedulingClass=idle` so a Plex transcode always wins. `ExecStart` runs
  `/opt/catcam/backend/.venv/bin/python` directly, so uv isn't needed at run time.
- **Updates** follow the Pi flow: `git pull --ff-only` in `/opt/catcam` and `uv sync` as `catcam`.
  Phase 1 has only a oneshot timer, so the next run picks up new code with no restart. Phase 2's
  long-running service makes jupiter a `make deploy` host with its own role. That needs `deploy.sh` to
  stop assuming every host keeps the repo at `~/dev/cam-pi` and runs it as the SSH user.
- **The private repo** needs a read-only deploy key for `catcam`, generated and printed by the install
  script when the clone fails, as `setup-pi.sh` does.

Generic home-server rules (layout, sudo, firewall, DNS fallback, Compose for Pi-hole and later Plex)
live in the `~/homeserver` repo (`github.com/mngue/homeserver`), not here.

## Privacy

Claude never opens, fetches, decodes or displays recordings, thumbnails, frames, snapshots or streams,
from the repo, `/srv/catcam`, a Pi over SSH, or the camera API. Tests use generated bytes.
Verification uses hashes, sizes, counts, `meta.json`, `archive.db` and `stats`; any step that needs
eyes on a clip is the user's. `/srv/catcam` being mode 750 under `catcam` enforces this on jupiter;
the camera API and SSH to pi4cam remain technically reachable from `michael` and are covered by the
rule, not by a lock.

## Out of scope (phase 1)

- Serving archived clips (phase 2), detection on jupiter (phase 3), push and Pi deletion (phase 4)
- Per-camera windows (one `max_age_days` covers all cameras until one needs different treatment)
- The data HDD (see the end of the plan for the move)
- Off-machine backups of the archive
