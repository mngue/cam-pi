# Phase 2: jupiter serves the UI

Date: 2026-10-29

Phase 1 (`2026-10-27-jupiter-main-store-design.md`) is running: jupiter holds a 14-day window of
every camera's clips in `/srv/catcam`, indexed in `archive.db`. This phase puts a UI on it.

## Problem

Today the browser talks to each Pi directly. `App.tsx` loads `/cameras` from whichever node served
the page and binds every call to that camera's `url`: the dashboard asks each Pi for its newest clip,
its newest cat clip and its status; the camera view streams from the Pi and lists the Pi's own
recordings. Nothing shows what jupiter holds, there is no view across cameras, and the recordings a
Pi shows are the ones its own disk has kept.

jupiter has the data (10k clips across cameras, keyed and paged for exactly this), a long uptime, and
is on the tailnet. It needs an app that answers the same routes the Pis do, from its own store, and
hands off to the Pi for what only the Pi has.

## Goal

A browser opens `http://jupiter:8100` and gets the existing Cat Cam UI, backed by jupiter:

- The **dashboard** shows every camera's newest clip and last cat sighting from `archive.db`, with
  live status relayed from each Pi.
- A **camera view** streams live from the Pi (through jupiter) and lists that camera's recordings
  from the archive, 14 days deep regardless of the Pi's disk.
- **Saving** a clip marks it on jupiter and on the Pi, so neither side deletes it.
- A **new "All cameras" view** lists recordings across cameras in one feed. This is the one thing the
  Pi UI can't do and the reason the index was shaped the way it is.

The Pis are untouched. Their UI keeps working; it just stops being the one you open.

## What stays the same

**The frontend's shape.** Every component takes a `baseUrl` and calls the node API on it. jupiter's
job is to be a valid `baseUrl`: answer `/cameras`, `/status`, `/recordings...`, `/stream`,
`/snapshot`, `/settings` with the same JSON and media the Pis send. Then the frontend needs almost no
changes to run against jupiter, and the same `frontend/dist` serves both.

**The URL scheme.** `/cameras` already returns each camera's `url`, and the frontend binds to it. On
jupiter, each camera's `url` is `http://jupiter:8100/cameras/<id>`, and every node route is mounted
under that prefix. The frontend never learns it's talking to a relay.

**The allowlist.** jupiter runs `IPAllowlistMiddleware` unchanged. A browser on the tailnet reaches
jupiter; jupiter reaches the Pis from its tailnet address; both hops are admitted as today.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| App | `catcam.server.app:app`, a second FastAPI entry point, never imports `catcam.camera` or `catcam.state` | The Pi app's lifespan starts the camera and the state machine; an "if no camera" branch would drag both onto x86 and make every Pi route conditional. A separate app that shares routers where it can is cleaner. |
| URL scheme | `GET /cameras` returns `[{id, name, url: "http://jupiter:8100/cameras/<id>"}]`; node routes live under `/cameras/{camera_id}/...` | The frontend already binds to `camera.url`. `/cameras/<id>/stream`, `/cameras/<id>/recordings`, `/cameras/<id>/settings` all map one to one. |
| Served from the archive | `/cameras/{id}/recordings` (list, by cursor), `/recordings/{rid}` (MP4 with Range), `/thumbnail`, `/detections`, `/frames/{name}` | These are files and rows jupiter holds. 14 days deep, served from a local SSD, no Pi involved. |
| Relayed to the Pi | `/stream`, `/stream/stop`, `/snapshot`, `/status`, `/settings` (GET and PATCH), `/recordings/start`, `/resources/*` | Only the Pi has the camera, its settings and its health. Relaying keeps one origin for the browser. `/stream/stop` matters: the frontend's pause button POSTs it to release the viewer, and without the forward the Pi counts a departed viewer for its 30 s stale timeout, holding phase 1's download pause. |
| The stream relay | One upstream connection to the Pi per browser viewer; jupiter streams bytes through with no buffering or fan-out | The Pi counts viewers by open `/stream` connections. A fan-out would make `viewer_count` 1 for any number of viewers, and phase 1's download pause (`viewer_count > 0`) would still work but the Pi's own "no viewers for 5 s → monitoring" would not. One-to-one keeps the Pi's model true. |
| Listing paging | Keyset cursor from `ArchiveIndex.page()`, exposed in the same `{recordings, has_more}` shape with a `next_cursor` field; `before=<timestamp>` from the frontend is accepted as a strict `ts < epoch(before)` bound (a `before_ts` parameter on `page()`, not a faked cursor) | `useRecordings` pages with `before=<last row's timestamp>` and the node's filter is strict, so the translation must exclude the row itself. Supporting both means no frontend change for the per-camera list, and the all-cameras list uses the cursor. |
| Saving | `POST /cameras/{id}/recordings/{rid}/saved` writes `archive.db`, then forwards to the Pi; a Pi failure is logged, not an error. The archive's flag wins: phase 1's sync stops mirroring `saved` from the Pi for clips jupiter has marked | Once the user saves on jupiter, jupiter owns the decision. Forwarding keeps the Pi's cleanup from deleting its copy. Mirroring from the Pi continues only for clips jupiter hasn't touched. |
| Deleting | Not supported on jupiter in phase 2: `DELETE /cameras/{id}/recordings` returns 405 and the frontend hides the control when `/status` reports `role: "archive"` | Retention is the delete policy. Hand-deleting from a 14-day rolling window buys little and would need a tombstone-or-recopy rule. Revisit if wanted. **Revisited in phase 4** (`2026-10-29-headless-pis-design.md`): Delete exists, and the Pi UI it was deferring to is gone. |
| All-cameras feed | `GET /recordings?cursor=&subject=&saved=` across cameras, each row carrying `camera_id` and `camera_name`; a new "All" entry on the dashboard | The reason for the index design. The dashboard's per-camera fan-out (`limit=1` and `subject=cat&limit=1` per camera) collapses to one query each. |
| Detections and frames | Served from `detections.json` and `frames/` as copied; phase 3 moves them into tables | Phase 1 already stores what the Pi produced. |
| Thumbnail `?v=` | Same immutable-cache contract: `thumbnail_sm.jpg` changes exactly once (analysis refresh), and `analyzed` flips with it | `recordingThumbnailUrl` keys on `analyzed`; the archive row's `analyzed` is set by the same refresh that replaces the file. |
| The Pi UI | Kept as is | Zero Pi changes in phase 2 (same rule as phase 1). It is the fallback when jupiter is down, and the only place to delete clips from a Pi. |
| `/status` on jupiter | `GET /status` (no camera) reports `role: "archive"`, clips and bytes per camera, last sync, disk free; `GET /cameras/{id}/status` is the Pi's, relayed, plus `archive: {clips, last_sync_at}` | The frontend's HealthModal gets jupiter's own health; the camera header's mode chip keeps the Pi's mode. |
| Frontend changes | Three: a role-aware dashboard entry for "All cameras", hiding delete when `role` is `archive`, and reading `next_cursor` when present | Everything else runs unchanged against jupiter's `baseUrl`s. The same build serves both. |
| Service | `catcam-server.service`, long-running uvicorn on `0.0.0.0:8100`, same hardening as the archive unit, `Restart=on-failure` | 8100 because `make dev` owns 8000. The firewall makes it tailnet-only. |
| Concurrency with the sync | Same `archive.db` in WAL; the server reads, the sync writes; `busy_timeout` covers overlap. Media files are renamed into place by the sync, so a read never sees a partial clip | Phase 1 chose WAL and atomic renames for this. |

## Routes

### Served by jupiter

| Route | Backed by |
| --- | --- |
| `GET /` and static | `frontend/dist` (the same build as the Pis) |
| `GET /cameras` | `config.json` `cameras`, each `url` rewritten to `http://<host>:8100/cameras/<id>` |
| `GET /status` | `ArchiveIndex.stats()`, disk free, `role: "archive"` |
| `GET /recordings` | `page()` across cameras, `camera_id` and `camera_name` per row |
| `GET /cameras/{id}/recordings` | `page(camera_id=id)`, `before=` translated to a cursor |
| `GET /cameras/{id}/recordings/{rid}` | `clips/<id>/<rid>/video.mp4` through `range_file_response` |
| `GET .../thumbnail`, `/detections`, `/frames/{name}` | The clip directory, with `IMMUTABLE_CACHE` |
| `POST .../saved` | `index.set_saved()`, then forwarded |
| `DELETE /cameras/{id}/recordings` | 405 |

### Relayed to the Pi (httpx, streaming where the response streams)

| Route | Notes |
| --- | --- |
| `GET /cameras/{id}/stream` | One upstream per request, `multipart/x-mixed-replace` passed through, closed when the browser goes |
| `POST /cameras/{id}/stream/stop` | Pass-through; releases the Pi's viewer |
| `GET /cameras/{id}/snapshot` | Pass-through |
| `GET /cameras/{id}/status` | Pass-through plus `archive: {...}` merged in |
| `GET`/`PATCH /cameras/{id}/settings` | Pass-through; settings belong to the node |
| `POST /cameras/{id}/recordings/start` | Pass-through |
| `GET /cameras/{id}/resources/*` | Pass-through |

An unreachable Pi answers 502 with `{error: "<camera> is unreachable"}`; the archive-backed routes
for that camera keep working, so a Pi being off never blanks its recordings.

## Code

`backend/catcam/server/`:

- `app.py`: the FastAPI app, lifespan (open `config.json`, build the camera map, warm nothing),
  the allowlist, routers, static mount. **Router order matters:** `mount_static_frontend` registers
  `GET /{path:path}`, a catch-all, so every API router is included before it, exactly as the Pi app
  does; a route added after it is unreachable. Reuses `catcam.api.static` and `catcam.api.range_response`
  (both camera-free) and `catcam.api.middleware`.
- `archive_routes.py`: the served routes over `ArchiveIndex` and the clips directory.
- `relay.py`: `NodeRelay(camera)` with `get(path)`, `patch(path, body)`, `stream(path)` built on one
  shared `httpx.AsyncClient`; the stream relay is an `async` generator that yields upstream chunks and
  closes the upstream in `finally`.
- `status.py`: jupiter's own `/status`.

`backend/catcam/archive/index.py` gains `set_saved(camera_id, rid, saved)` and `saved_by_server`
semantics (a column, so phase 1's `_refresh_flags` skips rows jupiter has set), and `page()` gains a
`before_ts` bound. Phase 1's sync is otherwise unchanged.

Frontend: `useStatus` learns `role`; `CameraDashboard` adds the "All" card when `role === "archive"`;
`RecordingList` hides bulk delete when `role === "archive"` and reads `next_cursor`.

## Running on jupiter

- `scripts/install-jupiter.sh` grows a `catcam-server.service` next to the archive unit:
  `ExecStart=/opt/catcam/backend/.venv/bin/uvicorn catcam.server.app:app --host 0.0.0.0 --port 8100`,
  `Restart=on-failure`, the same `User`, `Environment`, `ProtectSystem`, `ReadWritePaths`. The server
  needs `frontend/dist` in `/opt/catcam`, which means **jupiter becomes a deploy host**: `deploy.sh`
  builds the frontend on the laptop and rsyncs `dist` to each host. jupiter needs its own role in
  that script (checkout at `/opt/catcam` as `catcam`, restart `catcam-server` not `catcam`).
- `make update-jupiter` restarts `catcam-server` after the pull. A restart mid-stream drops the
  viewer's connection; the browser's `<img>` reconnects.
- Footage served by the server is read by the `catcam` user from `/srv/catcam`; the browser is on
  the tailnet. Nothing changes about who can read the files on disk.

## Open questions

1. **Does the Pi UI stay reachable in the hub sense?** With jupiter serving `/cameras`, nothing
   points a browser at a Pi's UI any more. Keep the Pi's own `http://venus:8000` as the fallback
   (yes, unchanged), but drop any idea of a Pi acting as a hub.
2. **Settings edits through jupiter or on the Pi?** Relayed (above). The one wrinkle is the
   `ntfy_topic` and `inference_enabled` keys, which phase 3 will want to own on jupiter; for now they
   are the Pi's.
3. **Saved on the Pi after jupiter pruned it.** A clip saved via the Pi UI that jupiter has already
   aged out comes back on the next sync (phase 1 already handles tombstone-then-saved). Fine.

## Out of scope

- Deleting from jupiter (405 for now)
- Detection on jupiter, the HDD move, Pi deletion (phases 3 and 4)
- A Pi "hub" mode: jupiter is the hub
