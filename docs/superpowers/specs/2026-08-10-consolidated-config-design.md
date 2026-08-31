# Consolidated configuration file

Date: 2026-08-10

## Problem

Configuration is spread across five places, and changing anything means knowing
which one owns it:

| Where | What |
| --- | --- |
| `backend/settings.json` | Motion thresholds, recording duration, ntfy topic, exposure — written by the Settings modal |
| `backend/cameras.json` | Camera registry; present means hub, absent means single-camera node |
| `Environment=` in the systemd unit | `CAMERA_PASS`, `CAMERA_USER`, `NTFY_TOPIC`, `SKIP_BUILD` |
| `scripts/run.sh` | Bind host and port |
| Code constants | Viewer timeout, 1 GB disk floor, motion algorithm internals |

The goal is one file to look at and edit. Backup and fresh-Pi setup benefit too,
but they are not what this is optimizing for.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Location | `backend/config.json`, git-ignored, `chmod 600` on every write | Holds the password. `catcam-config.json` is already the backup file written by `export_config.py`, so the live file needs its own name |
| Ownership | The app rewrites the whole file on Save | The user chose one file over comment preservation. Hand edits made while the app runs can be clobbered |
| Settings shape | The `settings` block keeps today's flat keys verbatim | `/settings` GET/PATCH and the frontend types keep working. This stays a config change, not an API change |
| Password source | `config.json` only. `CAMERA_USER`/`CAMERA_PASS` are read once by the migration to seed the file, then ignored | One source beats two. The migration seeding is what keeps a pre-existing systemd unit from locking the operator out on the first restart |
| Port and bind host | Stay in `scripts/run.sh` | Bash cannot read JSON without a new dependency, and a parse error at boot is a bad failure mode |
| Tuning constants | Stay in code | They do not vary per deployment |
| Password editing in the UI | Out of scope | Remains a file edit plus a restart |

## File format

```json
{
  "auth": { "username": "admin", "password": "…" },
  "cameras": [ { "id": "pi4cam", "name": "Cat Cam", "url": "" } ],
  "settings": {
    "motion_detection_enabled": true,
    "motion_threshold": 25.0,
    "motion_min_area": 0.5,
    "recording_duration": 30,
    "pre_record_seconds": 5,
    "retention_days": 30,
    "notifications_enabled": true,
    "ntfy_topic": "",
    "notification_cooldown": 300,
    "daily_resource_report_enabled": false,
    "daily_resource_report_time": "23:55",
    "detection_confidence": 0.5,
    "exposure_value": -1.5
  }
}
```

`cameras` absent or empty means single-camera node, exactly as a missing
`cameras.json` does today. `auth.username` absent means `admin`.

## Architecture

### New module: `backend/catcam/config/store.py`

Owns the file and nothing else:

```python
CONFIG_FILE: Path

def load(migrate: bool = True) -> dict  # read, migrate if needed, return the whole document
def save(document: dict)                # atomic write + chmod 600
def migrate_if_needed()                 # build from legacy files once, then rename them
```

Writes go through a `tempfile.mkstemp` file in the same directory, fsynced, then
`os.replace`d over the target, so a crash mid-write cannot leave a truncated
config — the same reason the thumbnail write is atomic. `mkstemp` creates the
file mode 600, so the plaintext password is never briefly world-readable and a
crash cannot leave a world-readable leftover; the unique name also keeps two
writers from interleaving into one temp file. The fsync is what stops a power
cut on the Pi's SD card leaving a present but zero-length `config.json`.

A module-level re-entrant lock serializes `migrate_if_needed()` and `save()`.
Startup reaches the store from two threads — the lifespan hook calls
`check_camera_health()` while the state machine's monitor thread calls
`get_settings()` — and both can find `config.json` missing. Unserialized, the
loser rebuilds a default document after the winner has already written the
migrated file and renamed the legacy files away, then replaces the operator's
real settings, cameras and password with defaults. `load()` and `save()` still
never raise.

Any top-level key the store does not model is carried through a load/save round
trip, so a hand-added key or a block written by a newer version is not silently
dropped on the next Save.

`load(migrate=False)` reads without migrating, for read-only consumers.

### Changed consumers

- `catcam/config/settings.py` reads and writes the `settings` block through the
  store instead of owning `settings.json`. Validation ranges and the `Settings`
  dataclass are unchanged.
- `catcam/config/camera_registry.py` reads the `cameras` block instead of
  `cameras.json`. `local_camera_fallback()` is unchanged.
- `catcam/api/middleware.py` reads `auth` from the store and nothing else. The
  environment is not consulted per request, so there is no second place to check
  when auth misbehaves and no stale `Environment=CAMERA_PASS=` quietly winning
  over an edited file.

Each module keeps one job; the store is the only thing that knows the file exists.

## Migration

On startup, when `config.json` is missing:

1. Read `settings.json` if present, else use `Settings()` defaults.
2. Read `cameras.json` if present, else an empty list.
3. Take `auth.username`/`auth.password` from `CAMERA_USER`/`CAMERA_PASS`, else
   the defaults (`admin` and empty).
4. Write `config.json` with mode 600.
5. Rename the legacy files to `settings.json.migrated` and `cameras.json.migrated`
   so there is no ambiguity about which file is live.

Idempotent: once `config.json` exists the migration never runs again. A machine
with no legacy files gets a default config written on first start.

## Error handling

A malformed `config.json` logs a loud error and falls back to in-memory
defaults, which means an empty password. Fail-closed auth then limits the app to
loopback: visibly broken from the network, and safe. This is preferred over
raising at startup, which under `Restart=on-failure` would produce a crash loop.

Because the app then runs on defaults, the next Save would write those defaults
over the only copy of the password and the camera registry. So a save that finds
an existing but unreadable or unparseable `config.json` first moves it to
`config.json.corrupt` and logs loudly, leaving the operator something to recover
from.

A failed write (ENOSPC, permissions) logs and leaves the previous file intact,
because the write is atomic.

## Testing

Store:

- round trip: save then load returns the same document
- the written file has mode 600
- an interrupted write leaves the previous file intact (temp file + replace)
- malformed JSON returns defaults and logs, rather than raising
- a save over an unparseable file moves it aside as `config.json.corrupt`
- unknown top-level keys survive a load/save round trip
- two callers racing the migration keep the migrated config, not defaults

Migration:

- legacy `settings.json` + `cameras.json` produce a config containing both, and
  the legacy files are renamed
- `CAMERA_PASS` in the environment lands in `auth.password`
- a second startup does not re-migrate or overwrite the live file
- no legacy files present writes a default config

Consumers:

- settings saved through the API land in the `settings` block and survive a reload
- an empty or absent `cameras` block behaves as a single-camera node
- auth reads the file only: with a password set in `config.json`, a different
  `CAMERA_PASS` in the environment is ignored
- seeding from the environment is one-time, not a live fallback: once
  `config.json` exists with an empty password, a `CAMERA_PASS` in the
  environment unlocks nothing
- the config export reads with `migrate=False` and creates or renames nothing,
  because `make export-config` can be run by another user or under sudo

## Out of scope

- Editing credentials from the UI.
- Moving the port or bind host out of `run.sh`.
- Changing the `/settings` API contract or any frontend code.
