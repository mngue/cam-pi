# Phase 4: the Pis push clips to jupiter

Date: 2026-10-29

Phases 1 to 3 are running. jupiter pulls every camera's last 14 days into `/srv/catcam` every
10 minutes, serves the UI from that archive, and runs all detection; both Pis have
`inference_enabled: false`. This phase reverses the clip arrow and removes the pull. Each Pi
uploads a clip as soon as it is finished, and pushing becomes the only way a clip reaches
jupiter. Once you switch it on per Pi, a Pi deletes its local copy after jupiter confirms it
has it.

This is the first phase that changes code the Pis run. It ships together with
`2026-10-29-headless-pis-design.md` (jupiter's Delete, API-only Pis), so the Pis change in one
deploy.

## Problem

- **Lag.** A clip reaches jupiter only on the next sync, up to 10 minutes after it was recorded.
  The UI, the cat badge and the "Cat on Venus" notification all wait for it.
- **The pull guesses what the Pi knows.** Every run lists ~8 pages per camera, polls `/status`
  for viewers, and diffs ids against the index to find what's new. A Pi knows the moment a clip
  is finished and whether anyone is watching.
- **Two writers.** jupiter's Delete must stop the pull copying a deleted clip back, and the
  pull's "re-copy if saved on the node" rule can still bring one back. Every pull-side fix adds
  another tombstone rule. With one writer, jupiter decides once, at ingest, whether it wants a
  clip.
- **The Pis' disks still decide what survives.** pi4cam has 1 GB free and deletes a clip for
  every one it records. Today that is safe only because the pull happens to copy each clip
  before pi4cam's oldest-first cleanup reaches it. Nothing ties a Pi's deletion to jupiter
  holding the clip.

## Goal

- A finished clip is on jupiter within seconds of recording, and its badge and notification
  follow within about a minute.
- Push is the only path into the archive. The pull's copy code is deleted in this phase, with no
  fallback period: this is a home project, and a Pi keeps every clip it hasn't uploaded, so a
  broken uploader delays clips rather than losing them.
- A clip deleted on jupiter never comes back, whatever retries or queued pushes follow.
- A Pi deletes a clip only after jupiter has confirmed it, and only when you have turned
  deletion on for that Pi.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| What a Pi uploads | `video.mp4` and `thumbnail_sm.jpg` plus a metadata body (`id`, offset-aware `timestamp`, `saved`). No detections or frames | Detection belongs to jupiter since phase 3; both Pis have inference off. |
| Protocol | One raw `PUT` per file, then a `commit`. No multipart | `python-multipart` isn't installed and isn't needed. Per-file PUTs keep each request small, and each file is verified against its own SHA-256 before the commit. |
| Staging and commit | Files land in `clips/<camera>/<id>.incoming/` via a per-request `<name>.<random>.part` + `os.replace()`, so a retry that overlaps a request jupiter is still reading never shares a part file. `commit` checks every declared file's hash and size, writes `meta.json`, renames the folder into place without replacing an existing one, then indexes the row (`analyzed = 0`) | The same "build aside, rename, index" order the pull used, so the reconcile and crash-recovery rules from phase 1 still cover it. |
| Idempotency | `commit` for a clip already indexed answers `200 {"status": "stored"}` and discards the staging folder. If the final folder already exists, the clip counts as stored | A retry after a lost response ends with one copy and one row. |
| Deleted clips | A tombstone always wins. `check` declines the id, a `PUT` answers `410`, and `commit` indexes with `ArchiveIndex.insert_unless_pruned`, one `INSERT … WHERE NOT EXISTS (SELECT 1 FROM pruned …)`. If that inserts nothing, the commit deletes the folder it just renamed into place and answers `410`. The Pi marks the clip `declined`. `PUT` and `commit` apply `check`'s whole decline rule (tombstoned, or outside the window and not saved), so `410` always means declined. Reconcile re-indexes through the same statement, so nothing on jupiter clears a tombstone any more | A retry, or a clip still queued on a Pi that was off when the delete was forwarded, must not bring a deleted clip back. A separate check before the write would leave a window; one statement leaves none. |
| Saved flag | jupiter owns it. A push carries the Pi's flag once, at commit, which covers clips saved on a Pi before it went headless. After that only jupiter's UI changes it. Forwarding saves to the Pi and `saved_by_server` go with the pull (the column stays, unused) | One writer for the flag as well as the clip. |
| Order | New clips first (the worker is woken when a recording finishes), then the backlog newest first | Freshness is the point of this phase. An un-uploaded clip is protected from pi4cam's cleanup (see "Pi deletion"), so the order costs nothing. |
| Check before upload | Every clip goes through `POST /ingest/{camera}/check` before any bytes: up to 200 ids (and each one's saved flag) per call. jupiter answers `have`, `want` or `decline` for each. The Pi marks `have` and `decline`, and uploads only `want`. A fresh clip is a check of one id | venus has ~12k clips in its DB and jupiter already holds every one inside the window. Checking in batches is 60 requests, not 12k uploads, and one path for new and old clips means no PUT of 8 MB is ever answered `409`. `decline` means tombstoned (saved or not), or outside jupiter's window and not saved. Clips recorded between the pull's removal and a Pi's first push are simply part of this backlog. |
| Queue | Two columns on the Pi's `recordings` table: `uploaded_at TEXT` and `upload_result TEXT` (`stored`, `have`, `declined` or `rejected`). A clip is pending while `uploaded_at IS NULL` | The queue survives restarts, jupiter outages and Wi-Fi drops with no new file. `repository._migrate()` adds the columns the same way it added `saved`. |
| Viewer pause | The worker checks `viewer_count` before each clip and between 256 KB chunks while uploading. With a viewer present it aborts the upload and waits | A Pi 4's MJPEG stream needs ~30 Mbit/s. An aborted upload just stays pending. |
| Retry | Exponential backoff from 30 s up to 10 min on connection errors, 5xx and `507`. `403` stops the worker and logs loudly until restart. Another `4xx` for one clip (bad id, hash mismatch twice) marks it `rejected` and moves on | A Pi jupiter doesn't recognise must not hammer it. One bad clip must not block the queue. |
| Auth | Each camera entry in jupiter's `config.json` gains `upload_from`: the Pi's tailnet address, or a list of them (IPv4 and IPv6). Ingest accepts a request for a camera only from one of its addresses, and answers `403` otherwise | The tailnet allowlist admits every tailnet device, which is too broad for writes. Tailscale ties an address to the device's key, and nothing proxies this server, so the peer address identifies the Pi with no secret to generate, store or rotate. A Pi re-added to the tailnet with a new address needs this line updated. If a proxy is ever put in front, this check must be revisited along with the allowlist. |
| Ingest endpoint | A new `catcam/server/ingest.py` router on jupiter's existing :8100 app, under `/ingest/{camera_id}/...` | The server already runs as `catcam` with `ReadWritePaths=/srv/catcam`, is tailnet-only and is allowlisted. No new unit or port. |
| Size and disk limits | Reject a file over 256 MB (`413`). Refuse with `507` when free space on the clips disk is below `min_free_bytes` | A runaway body can't fill the SSD. The Pi treats `507` like a 5xx and backs off. |
| Analysis | A new `catcam-analyze.timer` runs `python -m catcam.archive analyze` every minute under the same hardened, low-priority unit. With no flags it takes at most `analysis_batch` pending clips, counts them before loading the model (nothing pending is a one-line no-op), exits 0 with a warning when the model is missing, and sends the cat notification, but only for clips recorded in the last hour | Badges and "Cat on Venus" follow a push within about a minute without putting the detector into the web server. The batch cap leaves `maintain` a turn at the lock after an outage, and the age cap stops a drained backlog announcing a cat from 3 a.m. |
| The pull | Deleted. `sync` becomes `maintain`: reconcile, retention, upload health and alerts, every 30 minutes. `client.py` keeps only `status()`. The clip layout (`META_NAME`, `THUMBNAIL_NAME`, `FRAME_NAME`, `_is_valid_id`, `_meta`, `_index_row`, `_atomic_write_json`) moves to `catcam/archive/layout.py`, shared by ingest, reconcile and the server's routes | One writer. Reconcile and retention don't depend on how a clip arrived. |
| Upload health | `maintain` reads each camera's `/status` once and records the camera as failing in `sync_state` (the phase 1 table) when the Pi is unreachable, its `upload` block is missing or disabled, `last_error` is `forbidden`, or `pending > 0` with `last_success_at` over an hour old; otherwise as succeeding. The existing `camera_alerts` then alerts after `alert_after_hours` (6), once a day | It reuses the alert jupiter already has, with its grace period, so the minutes between the jupiter and Pi deploys never alert. |
| Pi deletion | With upload enabled, the Pi's `retention_days` rule (30 on both Pis) deletes only uploaded clips (`stored`, `have` or `declined`), so a stalled uploader never ages a clip out before jupiter has it. Beyond that, `upload.delete_after_upload` (default false) and `upload.keep_local_days` (default 2). When both are set, the Pi's cleanup deletes clips older than `keep_local_days` whose `upload_result` is `stored`, `have` or `declined`. The low-disk rule deletes uploaded clips first and touches an un-uploaded unsaved clip only when free space is under 256 MB, logging each one as lost-before-upload. Saved clips are never deleted | Only the free-space emergency can ever lose a clip jupiter doesn't have, and it says so. |
| Pi `/status` | Gains `upload: {enabled, pending, last_success_at, last_error, paused}`, relayed by jupiter as today | Visible in the Stats dialog through the relay, and read by `maintain`. |
| Pi analyzer, index, read routes | Stay. `recordings.db` is this phase's upload queue | Removing them is another Pi change for no gain. |

## Protocol

Every request must come from one of `{camera_id}`'s `upload_from` addresses, and `{id}` must be a valid `YYYY-MM-DD_HH-MM-SS` id (`_is_valid_id`, moved out of
`sync.py`).

```
POST /ingest/{camera_id}/check
  body   {"clips": [{"id": "2026-10-29_13-58-24", "saved": false}, ...]}   # ≤ 200
  200    {"have": [...], "want": [...], "decline": [...]}

PUT  /ingest/{camera_id}/{id}/files/{name}               # name ∈ {video.mp4, thumbnail_sm.jpg}
  header X-Content-SHA256: <hex>
  header X-Recording-Saved: true      # only for a saved clip, so the window rule can want it
  body   raw bytes, streamed
  204    stored in <id>.incoming/
  409    the clip is already indexed (the Pi marks it `have`)
  410    the clip is tombstoned (the Pi marks it `declined`)
  413 / 422 (hash mismatch) / 507

POST /ingest/{camera_id}/{id}/commit
  body   {"timestamp": "2026-10-29T13:58:24-04:00", "saved": false,
          "files": {"video.mp4": {"sha256": "...", "size": 7162113},
                    "thumbnail_sm.jpg": {"sha256": "...", "size": 18044}}}
  201    {"status": "stored"}       # new
  200    {"status": "stored"}       # already had it
  410    tombstoned, including by a delete that landed during the upload; staging discarded
  422    a declared file is missing or doesn't match; staging kept for a retry
```

`thumbnail_sm.jpg` is optional; a clip recorded before small thumbnails existed has none.
`video.mp4` is required. jupiter checks that `timestamp` parses and that its Pi-local wall time
is the id.

The body is read with `request.stream()` and written in chunks, so an 8 MB clip never sits in
memory. `IPAllowlistMiddleware` is a `BaseHTTPMiddleware`. On Starlette 0.38 that passes a request
stream through without buffering, and a test must pin this (see Testing).

## Flow

On a Pi with `upload.enabled`:

1. `_record()` finishes, inserts the row as today (`uploaded_at = NULL`) and wakes the upload
   worker.
2. The worker takes up to 200 pending clips, newest first, and sends them through `check`. It
   marks `have` and `decline` straight away.
3. For each `want`, newest first: if `viewer_count > 0` it waits. Otherwise it hashes the files,
   PUTs each one (aborting between chunks if a viewer appears), then commits.
4. On `200`/`201` it sets `uploaded_at = now` and `upload_result = 'stored'`. On `409` it records
   `have`, on `410` `declined`. On a backoff error it sleeps and retries the same clip.
5. With the queue empty it sleeps until woken or for 60 s.
6. The cleanup that already runs after each recording (`_free_disk_space`) applies the deletion
   rules above.

On jupiter:

1. `ingest.py` stages, verifies, commits and indexes the clip with `analyzed = 0`. The UI lists
   it straight away, with the trigger thumbnail and no badge.
2. Within a minute `catcam-analyze` detects, promotes the thumbnail, records detections and
   notifies.
3. Every 30 minutes `catcam-archive` runs `maintain`: reconcile, retention, upload health,
   alerts.

## What leaves the archive package

- `sync.py`: the window listing, `_copy_new`, `_copy_clip`, saved mirroring, the analysis
  refresh, the viewer pause and the `analysis_grace_seconds` handling. Reconcile, the camera
  summary line and the per-camera failure tracking stay, as `maintain.py` or a slimmed `sync.py`,
  whichever reads better.
- `client.py`: everything but `status()`.
- `config.py`: `max_age_days` stays (retention and `check`'s window). `page_size` and
  `analysis_grace_seconds` are ignored if present, so an existing config still loads.
- `reconcile` already skips `*.incoming/` (not a valid id), so an upload in progress is safe.
  It gains the job of removing `*.incoming/` folders older than an hour, which the ingest router
  also does on startup. Its re-index of a complete folder with no row goes through
  `insert_unless_pruned`, so a commit it races or a delete it races both end consistent.
- The server stops forwarding saves to the Pi. `set_saved` keeps writing `saved_by_server`,
  which is harmless and saves a migration; `update_flags` loses its only caller.
- `/ingest/{rest:path}` joins the server's unknown-API-path guard, so a bad ingest path is a
  JSON 404, not the SPA.
- `make archive-sync` becomes `make archive-maintain`, and `install-jupiter.sh` rewrites
  `catcam-archive.service` to run `maintain`.

## Data

Pi `recordings.db`:

```sql
ALTER TABLE recordings ADD COLUMN uploaded_at TEXT;
ALTER TABLE recordings ADD COLUMN upload_result TEXT;   -- stored | have | declined | rejected
CREATE INDEX IF NOT EXISTS idx_rec_pending ON recordings(timestamp) WHERE uploaded_at IS NULL;
```

Pi `config.json` (hand-edited over SSH, mode 600 as today):

```json
"upload": {
  "enabled": true,
  "url": "http://jupiter:8100",
  "camera_id": "pi4cam",
  "delete_after_upload": false,
  "keep_local_days": 2
}
```

`camera_id` is required because a Pi doesn't otherwise know the id jupiter's registry gives it.

jupiter `config.json`: each camera entry gains `"upload_from": "100.x.y.z"` (or a list). A camera
without it gets `403` from every ingest route.

`archive.db`: no schema change. `insert_unless_pruned` is a new query, not a new column.

## Failure modes

- **jupiter is down or rebooting.** Uploads back off and the queue grows in `recordings.db`.
  When jupiter returns, the queue drains newest first. With deletion on, nothing un-uploaded is
  deleted unless the Pi drops below 256 MB free.
- **A Pi's uploader is broken** (a bug, or a bad config after a reinstall). Nothing else copies
  its clips. The Pi keeps every clip it hasn't uploaded, `/status` shows `pending` climbing, and
  `maintain` alerts within the hour. Fix and restart; the queue drains.
- **The Pi restarts mid-upload** (a deploy, a crash). The staging folder on jupiter is cleaned
  after an hour. The clip is still pending on the Pi and is sent again.
- **The response to a commit is lost.** The retry's commit or PUT answers `200`/`409` and the Pi
  marks the clip stored.
- **A clip deleted on jupiter while `analyze` is working on it.** The delete doesn't take the
  archive lock (it would wait out a long analysis). `record_analysis` finds no row and writes
  nothing, and any `frames/` it recreated is a tombstoned leftover that the next reconcile
  removes.
- **A clip deleted on jupiter is pushed again.** `check` declines it, a `PUT` answers `410`, and
  a commit that races the delete inserts nothing and removes its folder.
- **A Pi's tailnet address changed** (it was re-added to the tailnet). `403`. The worker stops and
  logs, `/status` reports `last_error: "forbidden"`, and `maintain` alerts. Update `upload_from`
  in jupiter's config, restart `catcam-server`, then restart the Pi service.
- **jupiter's disk is low.** `507`, and the Pi backs off. The phase 1 alert and retention rules
  still apply.
- **A clip deleted on the Pi before upload** (the 256 MB emergency rule, or by hand). The worker
  finds the file missing, marks the clip `rejected` and logs it. It is gone.
- **A viewer watches for a long time.** Uploads wait and nothing is lost.

## Testing

All with generated bytes and synthetic clips, never footage.

- Ingest router (`create_app` with a temp config): address rules (another camera's address, an unlisted tailnet device, loopback, a camera with no `upload_from`, IPv6),
  id validation, hash mismatch `422`, `413`, `507`, commit happy path (folder in place,
  `meta.json`, row with `analyzed = 0`), commit idempotency, `check` classification across have,
  want, decline, tombstoned and saved cases (a tombstoned saved clip is declined), `410` on a
  `PUT` for a tombstoned clip, a commit after a delete that landed mid-upload (nothing indexed,
  no folder left, `410`), and stale staging cleanup.
- `insert_unless_pruned`: inserts a new row, inserts nothing for a tombstoned id, and leaves an
  existing row alone. Reconcile racing a commit (folder renamed, row not yet written) ends with
  one row and a `200`.
- `PUT` and `commit` for an unsaved clip outside the window answer `410`. Two overlapping PUTs of
  the same file both succeed and leave one verified file.
- `analyze` with nothing pending never loads the model, a missing model exits 0, the batch cap
  holds, and a cat clip recorded two hours ago is analyzed but not notified.
- A streamed 64 MB PUT through the full middleware stack. Peak RSS growth stays well under the
  body size, so nothing buffered it.
- Pi worker against the real ingest app over `httpx.ASGITransport`: a new clip uploads and is
  marked stored, the backlog drains via `check`, the viewer pause aborts mid-file and resumes,
  `403` stops the worker, `410` marks `declined`, backoff on `503`, one rejected clip doesn't
  block the next, and a restart mid-upload resends.
- Pi deletion rules with a fake disk: with upload on, `retention_days` skips un-uploaded clips
  (and with no upload block it behaves exactly as today); deletion off deletes nothing beyond that, deletion on keeps
  `keep_local_days`, the low-disk rule prefers uploaded clips, the emergency rule logs
  lost-before-upload, and saved clips are never deleted.
- `maintain`: reconciles (an `.incoming/` under an hour survives, an older one is removed),
  prunes, makes no listing or download request to any node, records a failure for each
  upload-health cause and a success for a healthy block, and alerts only after
  `alert_after_hours`.
- The package boundary: `catcam.upload` imports neither `catcam.camera` nor `catcam.state`, and
  takes `viewer_count` as a callable.

## Rollout

1. **Config.** Add each Pi's tailnet address (`tailscale ip -4 venus`, and `-6` if you like) as
   `upload_from` on its camera entry in jupiter's `config.json` (`sudoedit`), and the `upload`
   block to each Pi's `config.json` over SSH. The running code ignores both until the next
   step.
2. **jupiter.** Merge, then `make update-jupiter BUILD=1`. The pull stops, ingest and
   `catcam-analyze` start, and the recordings lists gain Edit/Delete. Clips recorded from here
   wait in the Pis' databases, so run step 3 straight after: until it lands, pi4cam's old
   cleanup still deletes its oldest clips when it's low on disk, without knowing about uploads
   (those are days old and already on jupiter, so a few minutes' gap costs nothing).
3. **Pis.** `make deploy` from the laptop. Each Pi restarts API-only and starts pushing. Within a
   few minutes both Pis' `/status` show `upload.pending` falling to 0, new clips appear in
   jupiter's UI within seconds, and badges follow within a minute.
4. **Deletion, when you want it.** `delete_after_upload: true` on pi4cam, then restart it. Its
   free space climbs to roughly two days of clips. venus has 300 GB free, so its deletion is
   optional.

To back out, revert the merge and `make update-jupiter`: the pull returns and copies whatever
it lacks, and the Pis' upload workers back off against a server with no ingest routes.

## Privacy

Clips travel Pi to jupiter over the tailnet, as they already do in the other direction. Nothing
leaves the two machines. Only a camera's own tailnet address may write its clips, and there is
no credential to leak. Claude never reads the clips at either end:
tests use generated bytes and synthetic MP4s, and rollout checks are counts, `/status` JSON and
log summary lines.

## Out of scope

- Removing the Pi's analyzer, index or recordings read routes.
- Resumable (ranged) uploads. Clips are ~8 MB, so a retry resends the whole file.
- Upload bandwidth caps. Add one if a Pi's live view stutters during a backlog with no viewer
  pause to explain it.
- officepi. It joins when it's powered on, with the same `upload_from` and `upload` steps. A camera is
  archived only if it pushes.

## Open questions

1. `keep_local_days: 2` as the default buffer, or tie it to free space instead (keep until
   below N GB)? Days are easier to reason about; free space adapts to the card size.
