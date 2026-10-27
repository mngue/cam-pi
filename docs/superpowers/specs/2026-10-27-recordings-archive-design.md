# Recordings archive on jupiter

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

pi4cam is pinned at the low-disk threshold, so it deletes a clip for every one it records. venus has
never deleted anything and shows the real rate: about 0.5 GB and 50 clips (~10 MB each) per camera per
day. History is lost on any node whose disk is small, and nothing outlives a dead SD card.

jupiter (OptiPlex, i5-6500, 16 GB RAM, x86-64 Ubuntu, always on, on the tailnet at `jupiter`) has the
disk and uptime the Pis lack. It has a 218 GB SSD with 180 GB free and no data drive yet.

## Goal

jupiter keeps a copy of every recording from every camera, pulled over the tailnet. Clips survive
the Pi's own cleanup, and the archive keeps far more history than any Pi can.

Later phases build on it (out of scope here): v2 shows archived clips in the existing UI, v3 re-runs
detection on jupiter with a bigger model, and v4 adds per-cat activity stats.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Transport | HTTP against each node's existing API (`/recordings`, `/recordings/{id}`, `/thumbnail`, `/detections`, `/frames/{name}`) | No change on the Pis and no SSH keys from jupiter to every Pi. jupiter is a tailnet device, so `IPAllowlistMiddleware` already admits it. The API only lists finished clips (`insert_recording` runs after FFmpeg exits), so the archive never sees a half-written MP4. |
| Pi side | Read-only. v1 never deletes, saves or changes anything on a Pi | The Pi's cleanup keeps working as it does today. The archive only has to pull clips before they're deleted. |
| Code location | New `backend/catcam/archive/` package in this repo | Reuses `config/store.py` for the camera list, the timestamp helpers, httpx and the test helpers. It must not import `catcam.camera` or `catcam.state`, so it runs on x86 with no picamera2. |
| Camera list | jupiter's own `backend/config.json` `cameras` block (the hub format: `id`, `name`, `url`) | Same registry the hub uses. v2 can run the app on jupiter as a hub with no new config. |
| Archive settings | A new top-level `archive` block in the same `config.json` | `store.py` preserves unknown top-level keys, so the Settings modal can't wipe it. |
| Layout | `<root>/<camera_id>/<recording_id>/` holding `video.mp4`, `thumbnail_sm.jpg`, `detections.json`, `frames/*.jpg` and `meta.json` | Mirrors a node's `recordings/` per camera, so `ffprobe`, the indexing scripts and a future v2 serve path all work on it as is. `meta.json` makes each directory self-describing without the DB. |
| Index | `<root>/archive.db` (SQLite), one row per `(camera_id, recording_id)` | Tracks what's copied, the saved/analyzed flags and sizes, so a run doesn't need to stat thousands of directories. It can be rebuilt from the `meta.json` files. |
| Unanalyzed clips | Skip a clip that isn't `analyzed` until it's 15 minutes old, then copy it anyway. If a later listing shows it analyzed, fetch the detections and frames then | Analysis usually finishes within a minute or two of a recording. Waiting avoids copying a clip twice, and the 15-minute cap covers nodes with inference off. |
| Saved flag | Mirror the Pi's flag while the Pi still lists the clip, then freeze it | The user saves and unsaves in the existing UI. Once the Pi deletes a clip, its last known flag is the one that stays. |
| Order | Oldest first, per camera | On a full Pi like pi4cam the oldest clips are the next to be deleted, and new clips aren't at risk. |
| Live view | Pause a camera's downloads while its `/status` mode is `streaming` | A Pi 4's MJPEG stream already needs ~30 Mbit/s. Pulling 10 MB clips at the same time would make the live view stutter. |
| Retention | Cap total archive size (`max_bytes`, default 100 GB) and keep at least `min_free_bytes` (default 20 GB) free on the archive's disk. Delete the oldest unsaved archived clips across all cameras until both hold. Saved clips are never deleted | The archive starts on the OS SSD, so it must never fill it. Moving to a data HDD later only means changing `root` and `max_bytes`. |
| Schedule | systemd timer every 10 minutes running a oneshot `python -m catcam.archive sync` | systemd won't start a oneshot that is still running, so a long first backfill can't overlap itself. No daemon to supervise. |
| Offline nodes | Log and skip a node whose `/status` fails, then catch up on a later run | officepi is off for days at a time. |

## Configuration

`backend/config.json` on jupiter:

```json
{
  "cameras": [
    { "id": "venus", "name": "Venus", "url": "http://venus:8000" },
    { "id": "pi4cam", "name": "Pi4 Cam", "url": "http://pi4cam:8000" },
    { "id": "officepi", "name": "Office", "url": "http://officepi:8000" }
  ],
  "archive": {
    "root": "/srv/catcam",
    "max_bytes": 107374182400,
    "min_free_bytes": 21474836480,
    "analysis_grace_seconds": 900,
    "page_size": 200
  },
  "settings": {}
}
```

Every `archive` key is optional, and the defaults are the values above.

## Architecture

### `backend/catcam/archive/`

- `config.py`: `ArchiveConfig` dataclass and `load_archive_config()`, which reads the `archive` block
  through `store.load(migrate=False)` and applies the defaults. Cameras come from the same load.
- `client.py`: `NodeClient(base_url, http: httpx.Client)`, a thin wrapper around the node API:
  `status()`, `iter_recordings()` (pages `/recordings?limit=page_size&before=<last timestamp>` until
  `has_more` is false, newest first), `detections(id)` (`None` on 404), and
  `download(path, dest)`, which streams to `dest.part` and then `os.replace()`s it into place.
  Takes an injected `httpx.Client` so tests can use `httpx.MockTransport`.
- `index.py`: SQLite for `archive.db`, holding the `archived` table:

  ```sql
  CREATE TABLE IF NOT EXISTS archived (
    camera_id     TEXT NOT NULL,
    recording_id  TEXT NOT NULL,
    timestamp     TEXT NOT NULL,   -- as returned by the node API (offset-aware ISO)
    size          INTEGER NOT NULL,
    analyzed      INTEGER NOT NULL,
    has_cat       INTEGER NOT NULL,
    has_human     INTEGER NOT NULL,
    saved         INTEGER NOT NULL,
    archived_at   TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,   -- last run the node still listed it
    PRIMARY KEY (camera_id, recording_id)
  );
  ```

- `sync.py`: `sync_camera(camera, client, index, config, now)` and `sync_all()`. Per camera:
  1. `status()`. On error, log and return. If the mode is `streaming`, log and return without
     downloading. Flag updates still run on the next pass.
  2. List every recording, then update `saved`, `analyzed` and `last_seen_at` for clips already in
     the index.
  3. For archived clips that are now analyzed but weren't when copied, fetch `detections.json` and
     its frames.
  4. Copy new clips oldest first. Skip any that are unanalyzed and younger than
     `analysis_grace_seconds`. Each clip is built in `<id>.tmp/` and renamed into place when complete,
     then written to the index. A leftover `.tmp/` from a killed run is deleted and redone.
  5. Between clips, re-check `status()` every ~20 clips so a viewer who opens the live view mid-backfill
     pauses it.
- `retention.py`: `enforce(index, config)` runs once after all cameras sync. It deletes the oldest
  unsaved clips across all cameras until total size ≤ `max_bytes` and free space ≥ `min_free_bytes`.
  If only saved clips remain, it logs a warning and stops, just like `_free_disk_space`.
- `__main__.py`: `python -m catcam.archive sync [--camera ID] [--limit N] [--dry-run]` plus
  `python -m catcam.archive stats` (clips and bytes per camera, oldest and newest). `--dry-run`
  lists what would be copied and deleted, with sizes, and touches nothing.

### Files per clip

| File | Source | When |
| --- | --- | --- |
| `video.mp4` | `GET /recordings/{id}` | Always |
| `thumbnail_sm.jpg` | `GET /recordings/{id}/thumbnail` (a 404 is fine) | Always |
| `detections.json` | `GET /recordings/{id}/detections` | Once the clip is analyzed |
| `frames/<name>.jpg` | `GET /recordings/{id}/frames/<thumbnail>` for each frame in `detections.json` | Once the clip is analyzed |
| `meta.json` | The `/recordings` row plus `camera_id` and `archived_at` | Always, rewritten when flags change |

The full-size `thumbnail.jpg` isn't exposed by the API and isn't copied. v2 and v3 only need the
video and the small thumbnail.

### Install on jupiter

A `make install-archive` target, run on jupiter, does the following:

- `uv sync`. This works on x86 because picamera2 comes from apt on the Pis and isn't in `pyproject.toml`.
- Creates `root` owned by `michael`.
- Writes `catcam-archive.service` (oneshot, `User=michael`,
  `WorkingDirectory=~/dev/cam-pi/backend`, `ExecStart=uv run python -m catcam.archive sync`,
  `Nice=10`, `IOSchedulingClass=idle`) and `catcam-archive.timer`
  (`OnBootSec=5min`, `OnUnitActiveSec=10min`).
- Runs `systemctl enable --now catcam-archive.timer`.

jupiter is not added to `DEPLOY_HOSTS`, because `deploy.sh` restarts `catcam.service` and builds a
frontend, which jupiter doesn't run in v1. Updates are `git pull && make install-archive`.

## Error handling

- **A node goes away mid-download.** The `.part` and `.tmp/` files are left behind and the camera is
  skipped. The next run deletes the `.tmp/` and starts that clip again. Clips are small, so there's no
  ranged resume.
- **The Pi deletes a clip between the listing and the download (404).** Skip it and log at info. It's
  gone, and nothing can bring it back.
- **The archive disk fills up mid-run.** Check free space before each clip. Below `min_free_bytes`,
  run retention once. If it's still low, stop the run.
- **Clock and time zone.** Recording IDs are Pi-local `YYYY-MM-DD_HH-MM-SS`, and timestamps are stored
  as the API returns them, with the offset. All nodes are in one zone, so ordering by timestamp across
  cameras is safe.

## Testing

All tests are offline, using `httpx.MockTransport` for a fake node and `tmp_path` for the root:

- Pagination follows the `before` cursor until `has_more` is false.
- An unanalyzed young clip is skipped. An unanalyzed clip past the grace period is copied, and its
  detections arrive on a later run once it's analyzed.
- A killed copy leaves no index row, and the next run cleans up `.tmp/` and completes the clip.
- A 404 on a listed clip is skipped and doesn't end the run.
- An offline node and a node in `streaming` mode copy nothing, and the other cameras still sync.
- The saved flag mirrors while the node lists the clip and freezes once it doesn't.
- Retention deletes the oldest unsaved clips across cameras, never saved ones, and stops with a
  warning when only saved clips remain.
- `--dry-run` writes nothing.
- A package-boundary test checks that importing `catcam.archive` doesn't import `catcam.camera`
  or `catcam.state`.

## Out of scope (v1)

- Serving archived clips (v2), re-analysis (v3) and stats (v4)
- Deleting clips from a Pi once they're archived
- A data HDD (see the end of the plan for the move)
- Backups of the archive itself
