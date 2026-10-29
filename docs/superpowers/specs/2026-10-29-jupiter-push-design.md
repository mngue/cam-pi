# Phase 4: the Pis push clips to jupiter

Date: 2026-10-29

Phases 1 to 3 are running. jupiter pulls every camera's last 14 days into `/srv/catcam` every
10 minutes, serves the UI from that archive, and runs all detection; both Pis have
`inference_enabled: false`. This phase reverses the clip arrow. Each Pi uploads a clip as soon
as it is finished. Once you switch it on per Pi, a Pi deletes its local copy after jupiter
confirms it has it.

Push replaces the pull rather than joining it. With two writers into one archive, deleting on
jupiter got hard: a clip deleted while the pull was copying it came back, and every fix needed
another rule about tombstones and saved flags. With one writer, jupiter decides once, at ingest,
whether it wants a clip. The pull runs only as a safety net through the rollout, is switched off
per camera once that camera's push is proven, and its copy code is then deleted.

This is the first phase that changes code the Pis run.

## Problem

- **Lag.** A clip reaches jupiter only on the next sync, up to 10 minutes after it was recorded.
  The UI, the cat badge and the "Cat on Venus" notification all wait for it.
- **The pull guesses what the Pi knows.** Every run lists ~8 pages per camera, polls `/status`
  for viewers, and diffs ids against the index to find what's new. A Pi knows the moment a clip
  is finished and whether anyone is watching.
- **The Pis' disks still decide what survives.** pi4cam has 1 GB free and deletes a clip for
  every one it records. Today that is safe only because the pull happens to copy each clip
  before pi4cam's oldest-first cleanup reaches it. Nothing ties a Pi's deletion to jupiter
  holding the clip.
- **Two writers.** jupiter's Delete (`2026-10-29-headless-pis-design.md`) must stop the pull
  copying a deleted clip back, and the pull's "re-copy if saved on the node" rule can still
  bring one back. Every pull-side fix adds another tombstone rule.

## Goal

- A finished clip is on jupiter within seconds of recording, and its badge and notification
  follow within about a minute.
- A Pi deletes a clip only after jupiter has confirmed it, and only when you have turned
  deletion on for that Pi.
- Push is the only way a clip reaches jupiter. The pull keeps running as a safety net only
  until a camera's push is proven, then stops for that camera, and its code is removed once no
  camera uses it.
- A clip deleted on jupiter never comes back, whatever retries or queued pushes follow.
- A Pi with no `upload` block behaves exactly as it does today: no thread, no requests.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| What a Pi uploads | `video.mp4` and `thumbnail_sm.jpg` plus a metadata body (`id`, offset-aware `timestamp`, `saved`). No detections or frames | Detection belongs to jupiter since phase 3; both Pis have inference off. A Pi with inference still on is analyzed again on jupiter like any other clip, with one detector and one source of truth. |
| Protocol | One raw `PUT` per file, then a `commit`. No multipart | `python-multipart` isn't installed and isn't needed. Per-file PUTs keep each request small, and each file is verified against its own SHA-256 before the commit. |
| Staging and commit | Files land in `clips/<camera>/<id>.incoming/` via `.part` + `os.replace()`. `commit` checks every declared file's hash and size, writes `meta.json`, renames the folder into place, then upserts the row (`analyzed = 0`, `source = 'push'`) | The same "build aside, rename, index" order the pull uses, so the reconcile and crash-recovery rules from phase 1 cover it. |
| Idempotency | `commit` for a clip already indexed answers `200 {"status": "stored"}` and discards the staging folder. The final rename never replaces an existing folder: if one exists, the clip counts as already stored | A retry after a lost response, or a push racing the pull for the same clip, ends with one copy and one row. Today `_copy_clip` deletes an existing folder before renaming; that changes to the same never-replace rule (see "The pull"). |
| Order | New clips first (the worker is woken when a recording finishes), then the backlog newest first | Freshness is the point of this phase. pi4cam's cleanup deletes oldest first, but an un-uploaded clip is protected from it (see "Pi deletion"), so the order costs nothing. |
| Backlog on first enable | `POST /ingest/{camera}/check` with up to 200 ids (and each one's saved flag) per call. jupiter answers `have`, `want` or `decline` for each. The Pi marks `have` and `decline` without sending bytes | venus has ~12k clips in its DB and jupiter already holds every one inside the window. Checking in batches is 60 requests, not 12k uploads. `decline` means tombstoned (deleted on jupiter or pruned by retention), whether saved or not, or outside jupiter's window and not saved, so jupiter would prune it anyway. |
| Deleted clips | A tombstone always wins. `check` declines the id, a `PUT` answers `410`, and `commit` indexes with `ArchiveIndex.insert_unless_pruned`, one `INSERT … WHERE NOT EXISTS (SELECT 1 FROM pruned …)`. If that inserts nothing, the commit deletes the folder it just renamed into place and answers `410`. The Pi marks the clip `declined` | A retry after a lost response, or a clip still queued on a Pi that was off when the delete was forwarded, must not bring a deleted clip back. A separate check before the write would leave a window; one statement leaves none. |
| Saved flag | jupiter owns it. A push carries the Pi's flag once, at commit, which covers clips saved on a Pi before it went headless. After that only jupiter's UI changes it. Forwarding saves to the Pi, `saved_by_server` and the pull's flag mirroring all go when the pull is retired | One writer for the flag as well as the clip. The Pi's copy is temporary, so its flag only needs to protect that copy until upload. |
| Queue | Two columns on the Pi's `recordings` table: `uploaded_at TEXT` and `upload_result TEXT` (`stored`, `have` or `declined`). A clip is pending while `uploaded_at IS NULL` | The queue survives restarts, jupiter outages and Wi-Fi drops with no new file. `repository._migrate()` adds the columns the same way it added `saved`. |
| Viewer pause | The worker checks `viewer_count` before each clip and between 256 KB chunks while uploading. With a viewer present it aborts the upload and waits | A Pi 4's MJPEG stream needs ~30 Mbit/s. This is a local read where the pull needed a `/status` round trip, and an aborted upload just stays pending. |
| Retry | Exponential backoff from 30 s up to 10 min on connection errors, 5xx and `507`. `401`/`403` stop the worker and log loudly until restart. A `4xx` for one clip (bad id, hash mismatch twice) marks that clip `upload_result = 'rejected'` and moves on | A wrong token must not hammer jupiter. One bad clip must not block the queue. |
| Auth | A bearer token per camera. The Pi keeps it in a new top-level `upload` block of its `config.json`. jupiter keeps only `upload_token_sha256` on that camera's entry in its own `config.json` and compares in constant time | The tailnet allowlist admits every tailnet device, which is too broad for writes. `settings` is returned by `GET /settings` to the browser (and relayed by jupiter), so the token must not live there. `store.py` already preserves unknown top-level blocks. |
| Token tooling | `python -m catcam.archive token <camera_id>` prints a new token and the matching `upload_token_sha256` line. The token is shown once and never logged | Avoids hand-computing hashes. The output carries no footage. |
| Ingest endpoint | A new `catcam/server/ingest.py` router on jupiter's existing :8100 app, under `/ingest/{camera_id}/...` | The server already runs as `catcam` with `ReadWritePaths=/srv/catcam`, is tailnet-only and is allowlisted. It needs no new unit or port. |
| Size and disk limits | Reject a file over 256 MB (`413`). Refuse with `507` when free space on the clips disk is below `min_free_bytes` | A runaway body can't fill the SSD. The Pi treats `507` like a 5xx and backs off. |
| Analysis | A new `catcam-analyze.timer` runs `python -m catcam.archive analyze` (pending clips only) every minute under the same hardened, low-priority unit as the sync, and sends the cat notification the sync sends today | Badges and "Cat on Venus" follow a push within about a minute without putting the detector into the web server. `analyze` already takes `archive.lock` and is a no-op when nothing is pending. |
| The pull, during rollout | Stays on its timer, moved from every 10 minutes to every 30. A new `archive.pull_delay_seconds` (default 1800 once push is on) makes it skip clips younger than that, analyzed or not. Every clip it does copy is logged as `fallback` and counted. It indexes through `insert_unless_pruned` and loses its "re-copy if saved on the node" rule | It catches only what a push missed while push is unproven, and the count says how often that happens. The delay replaces `analysis_grace_seconds`, which exists only for node analysis and is already 0. |
| Retiring the pull | Each camera entry in jupiter's `config.json` gains `pull` (default true). `pull: false` stops listing and copying that camera; reconcile, retention, upload health and alerts still run. Once every camera has run a week with `pull: false`, a follow-up change deletes the copy path and renames the command to `maintain` | Switching it off per camera is reversible while the code is still there. Deleting it afterwards is what leaves jupiter with one writer. |
| Upload health | The `catcam-archive` run reads each camera's `/status` `upload` block (it already polls `/status`) and alerts through `alerts.py`, once a day per cause, when `pending > 0` and `last_success_at` is over an hour old, or `last_error` is `unauthorized` | With the pull gone, nothing else notices a Pi that stopped pushing. This replaces the `fallback` count as the health signal. |
| Provenance | `archive.db` schema v4: `recordings.source TEXT` (`pull` or `push`, NULL for rows from before v4) | It lets the rollout measure push coverage (`push` vs `pull` per camera per day) with a `GROUP BY` instead of reading logs. |
| Pi deletion | `upload.delete_after_upload` (default false) and `upload.keep_local_days` (default 2). When both are set, the Pi's cleanup deletes clips older than `keep_local_days` whose `upload_result` is `stored`, `have` or `declined`. The low-disk rule deletes uploaded clips first and touches an un-uploaded unsaved clip only when free space is under 256 MB, logging each one as lost-before-upload. Saved clips are never deleted, as today | The Pi stays a full backup until you switch deletion on. With it on, only the free-space emergency can ever lose a clip jupiter doesn't have, and it says so. The 2-day buffer is a second copy while jupiter's disk is the only other one, and the window to re-push by hand (clear `uploaded_at`) if an ingest bug ever stored a bad clip. |
| Pi `/status` | Gains `upload: {enabled, pending, last_success_at, last_error, paused}`, relayed by jupiter as today | Visible in the Stats dialog through the relay, with no new route. |
| Pi UI, analyzer, index | The Pi UI goes in this phase's Pi deploy (`2026-10-29-headless-pis-design.md`, its tasks 3–4), and jupiter's Delete ships in this phase's jupiter step (its task 1). The analyzer and `recordings.db` stay: the database is this phase's upload queue | Pi changes land in one deploy. Removing the analyzer is a separate, later change. |

## Protocol

All requests carry `Authorization: Bearer <token>`. `{camera_id}` must match the token's camera
entry, and `{id}` must be a valid `YYYY-MM-DD_HH-MM-SS` id (the pull's `_is_valid_id`).

```
POST /ingest/{camera_id}/check
  body   {"clips": [{"id": "2026-10-29_13-58-24", "saved": false}, ...]}   # ≤ 200
  200    {"have": [...], "want": [...], "decline": [...]}

PUT  /ingest/{camera_id}/{id}/files/{name}               # name ∈ {video.mp4, thumbnail_sm.jpg}
  header X-Content-SHA256: <hex>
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

`thumbnail_sm.jpg` is optional. A clip recorded before small thumbnails existed has none, as the
pull already allows. `video.mp4` is required. jupiter checks that `timestamp` parses and that its
Pi-local wall time is the id.

The body is read with `request.stream()` and written in chunks, so an 8 MB clip never sits in
memory. `IPAllowlistMiddleware` is a `BaseHTTPMiddleware`. On Starlette 0.38 that passes a request
stream through without buffering, and a test must pin this (see Testing).

## Flow

On a Pi with `upload.enabled`:

1. `_record()` finishes, inserts the row as today (`uploaded_at = NULL`) and wakes the upload
   worker.
2. The worker takes the newest pending clip. If `viewer_count > 0` it waits. Otherwise it hashes
   the files, PUTs each one (aborting between chunks if a viewer appears), then commits.
3. On `200`/`201` it sets `uploaded_at = now` and `upload_result = 'stored'`. On `409` it records
   `have`. On a backoff error it sleeps and retries the same clip.
4. With the queue empty it sleeps until woken or for 60 s. Every 60 s it also batches up to 200
   pending ids through `check`, so a backlog of clips jupiter already has drains without uploads.
5. The cleanup that already runs after each recording (`_free_disk_space`) applies the deletion
   rules above when `delete_after_upload` is on.

On jupiter:

1. `ingest.py` stages, verifies, commits and indexes the clip as `source = 'push'`,
   `analyzed = 0`. The UI lists it straight away, with the trigger thumbnail and no badge.
2. Within a minute `catcam-analyze` detects, promotes the thumbnail, records detections and
   notifies, exactly as the sync does today.
3. Every 30 minutes `catcam-archive` reconciles, runs retention, checks each camera's upload
   health and alerts. For a camera still on `pull: true` (rollout only) it also mirrors saved
   flags and copies any clip older than `pull_delay_seconds` that it lacks (`fallback`).

## The pull during rollout

- `_copy_clip` indexes through `insert_unless_pruned`. If that inserts nothing, the clip was
  deleted on jupiter during the copy: it removes the folder it renamed into place and counts the
  clip as skipped. The rule that re-copies a tombstoned clip when the node lists it as saved is
  removed.
- `_copy_clip` never replaces an existing final folder. Just before copying, it rechecks
  `index.get()`. If the clip is indexed, or the folder appears during the copy, it discards its
  `.tmp/` and counts the clip as already held.
- `reconcile` leaves `*.incoming/` folders alone unless they're older than an hour. Without this
  it would delete an upload in progress, because staging has no `meta.json`. The ingest router
  also deletes its own stale staging on startup.
- `pull_delay_seconds` replaces the grace check in `_copy_new`: skip any clip younger than it,
  whatever its `analyzed` flag. Default 900, so behaviour matches today's grace until push is on,
  then set to 1800.
- The camera summary line gains `fallback N`, the clips copied by the pull that the push hadn't
  delivered.
- A camera with `pull: false` skips the listing, copying, saved mirroring, analysis refresh and
  viewer pause. Its run is one `/status` GET for upload health.

## Retiring the pull

When every camera has run a week with `pull: false` and no upload-health alert:

- `sync.py` loses the window listing, `_copy_new`, `_copy_clip`, saved mirroring, the analysis
  refresh, the viewer pause, the `fallback` count and `pull_delay_seconds`/`analysis_grace_seconds`.
  `client.py` keeps only `status()`. The `pull` key is then ignored.
- `saved_by_server` stops being written, and the server stops forwarding saves to the Pi. The
  column stays, because dropping it buys nothing.
- `python -m catcam.archive sync` becomes `maintain` (reconcile, retention, upload health,
  alerts). `install-jupiter.sh` rewrites `catcam-archive.service` in the same change.
- What remains: `archive.db`, ingest, `catcam-analyze`, retention and alerts. Every clip on
  jupiter arrived by push or was copied before this change.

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
  "token": "…",
  "delete_after_upload": false,
  "keep_local_days": 2
}
```

`camera_id` is required because a Pi doesn't otherwise know the id jupiter's registry gives it.

jupiter `config.json`: each camera entry may gain `"upload_token_sha256": "<hex>"`. A camera
without it gets `401` from every ingest route. Each entry may also gain `"pull": false` (default
true). `archive.pull_delay_seconds` is new and is removed with the pull.

`archive.db` schema v4: `ALTER TABLE recordings ADD COLUMN source TEXT;`

## Failure modes

- **jupiter is down or rebooting.** Uploads back off and the queue grows in `recordings.db`.
  When jupiter returns, the queue drains newest first. With deletion on, nothing un-uploaded is
  deleted unless the Pi drops below 256 MB free.
- **The Pi restarts mid-upload** (a deploy, a crash). The staging folder on jupiter is left
  behind and cleaned after an hour. The clip is still pending on the Pi and is sent again.
- **The response to a commit is lost.** The retry's commit or PUT answers `200`/`409` and the Pi
  marks the clip stored.
- **A clip deleted on jupiter is pushed again** (a retry after a lost response, or a clip still
  queued on a Pi that was off when the delete was forwarded). `check` declines it, a `PUT`
  answers `410`, and a commit that races the delete inserts nothing and removes its folder. The
  Pi marks the clip `declined`.
- **A Pi's uploader is broken** (a bug, or a bad config after a reinstall). Once the pull is off,
  nothing else copies its clips. The Pi keeps every clip it hasn't uploaded (deletion touches
  uploaded clips only, apart from the logged 256 MB emergency), `/status` shows `pending`
  climbing, and jupiter's upload-health alert fires within the hour.
- **Push and pull race for one clip** (rollout only). Both build aside. The first rename wins, the second sees
  the folder or the row and discards its copy. With `pull_delay_seconds` at 1800 this needs a
  push stuck for half an hour.
- **A wrong or rotated token.** `401`. The worker stops and logs, and `/status` reports
  `last_error: "unauthorized"`. Fix the config and restart the Pi service.
- **jupiter's disk is low.** `507`, and the Pi backs off. The phase 1 alert and retention rules
  still apply.
- **A clip deleted on the Pi before upload** (by the 256 MB emergency rule, or by hand). The
  worker finds the file missing, marks the clip `rejected` and logs it. The pull can't fetch it
  either, so it is gone, and the warning says so.
- **A viewer watches for a long time.** Uploads wait and nothing is lost. While the pull
  still runs, its `/status` check pauses it too, as today.

## Testing

All with generated bytes and synthetic clips, never footage.

- Ingest router (`create_app` with a temp config): token rules (missing, wrong, other camera's),
  id validation, hash mismatch `422`, `413`, `507`, commit happy path (folder in place,
  `meta.json`, row with `source = 'push'`, `analyzed = 0`), commit idempotency, `check`
  classification across have, want, decline, tombstoned and saved cases (a tombstoned saved
  clip is declined), `410` on a `PUT` for a tombstoned clip, a commit after a delete that landed
  mid-upload (nothing indexed, no folder left, `410`), and stale staging cleanup.
- `insert_unless_pruned`: inserts a new row, inserts nothing for a tombstoned id, and leaves an
  existing row alone.
- A streamed 64 MB PUT through the full middleware stack. Peak RSS growth stays well under the
  body size, so nothing buffered it.
- Pi worker against the real ingest app over `httpx.ASGITransport`: a new clip uploads and is
  marked stored, the backlog drains via `check`, the viewer pause aborts mid-file and resumes,
  `401` stops the worker, backoff on `503`, one rejected clip doesn't block the next, and a
  restart mid-upload resends.
- Pi deletion rules with a fake disk: deletion off deletes nothing, deletion on keeps
  `keep_local_days`, the low-disk rule prefers uploaded clips, the emergency rule logs
  lost-before-upload, and saved clips are never deleted.
- The pull: no rename over an existing folder, `.incoming/` survives reconcile, `pull_delay`
  skips young clips, `fallback` is counted, a clip deleted mid-copy stays deleted even when the
  node lists it as saved, and a `pull: false` camera is never listed or copied.
- Upload health: a stale `pending`, an `unauthorized` worker and an unreachable Pi each alert
  once a day, and a healthy upload block alerts nothing.
- Retirement (the follow-up change): `maintain` reconciles, prunes and alerts with no node
  listing, and the unit runs it.
- The package boundary: `catcam.upload` imports neither `catcam.camera` nor `catcam.state`, and
  takes `viewer_count` as a callable.

## Rollout

1. **jupiter first.** Deploy ingest, schema v4, the analyze timer and the pull changes with
   `pull_delay_seconds` left at 900, plus jupiter's Delete (`make update-jupiter BUILD=1`).
   Nothing pushes yet. The only visible change is Edit/Delete in the recordings lists.
2. **Pi code, inert.** `make deploy` ships `catcam/upload/` to every Pi and makes them API-only
   (headless-Pis tasks 3–4). With no `upload` block the worker starts nothing. Check both Pis'
   logs and `/status`, and that `http://venus:8000/` is the text page.
3. **pi4cam pushes.** Generate its token, add the hash to jupiter's config and the `upload`
   block to pi4cam's (`delete_after_upload: false`), then restart pi4cam's service. The backlog
   drains through `check` in a minute or two. New clips show up in jupiter's UI within seconds,
   with badges within a minute.
4. **Pull becomes the safety net.** Set `pull_delay_seconds: 1800`. Watch a day: `fallback 0` on
   pi4cam, and `source = 'push'` for every new pi4cam row.
5. **venus pushes.** Same steps.
6. **Pull off, pi4cam first.** After a week with `fallback 0` on pi4cam, set `"pull": false`
   on its jupiter camera entry. Its summary line drops to the upload-health check. venus follows
   after its own week.
7. **Deletion, pi4cam first.** With pi4cam's pull off, set `delete_after_upload: true`. pi4cam's
   free space climbs to roughly two days of clips and the lost-before-upload count stays at
   zero. venus has 300 GB free, so its deletion is optional.
8. **Retire the pull.** Once both cameras have run a week with `pull: false` and no
   upload-health alert, merge the retirement change and `make update-jupiter`.

Steps 1 to 7 can each be undone on their own: remove the `upload` block, set the delay back to
900, or set `pull` back to true. Step 8 is the point of no return for the pull, so it waits for
the evidence.

## Privacy

Clips travel Pi to jupiter over the tailnet, as they already do in the other direction. Nothing
leaves the two machines. The token is a write credential for one camera's clips. It is never
logged, never in `settings`, and never in the repo. Claude never reads the clips at either end:
tests use generated bytes and synthetic MP4s, and rollout checks are counts, `/status` JSON and
log summary lines.

## Out of scope

- Removing the Pi's analyzer or index (its UI is removed by the headless-Pis change)
- Resumable (ranged) uploads. Clips are ~8 MB, so a retry resends the whole file.
- Upload bandwidth caps. Add one if a Pi's live view stutters during a backlog with no viewer
  pause to explain it.
- Removing the Pi's recordings read routes (listing, video, thumbnail, detections, frames).
  Nothing calls them once the pull is retired, but removing them costs another Pi deploy and
  gains nothing.
- officepi. It joins when it's powered on, with the same push steps. After step 8 a camera is
  archived only if it pushes.

## Open questions

1. `keep_local_days: 2` as the default buffer, or tie it to free space instead (keep until
   below N GB)? Days are easier to reason about; free space adapts to the card size.
