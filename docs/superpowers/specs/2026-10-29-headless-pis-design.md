# jupiter is the only UI

Date: 2026-10-29

Since phase 2, `http://jupiter:8100` serves the full Cat Cam UI. It has a card per camera, and
each card opens that camera's live view (relayed from the Pi) and its recordings (from the
archive). It also has an "All cameras" feed. Each Pi still serves its own copy of the UI on
:8000, and one Pi can act as a hub over the others. This change makes jupiter the only UI and
brings it to feature parity with the Pi's, which means adding Delete.

## Goal

- jupiter's UI does everything a Pi's UI does today, with the same cards, live view, recordings,
  save star, Stats, Settings, snapshot and manual REC. It adds bulk Delete.
- A Pi serves no UI. Its :8000 is an API that jupiter talks to.
- The frontend is built for, and deployed to, jupiter only.

## What jupiter's UI is missing today

Delete is the only gap. Everything else in the Pi UI is either served from the archive or
relayed to the Pi under `/cameras/<id>/`. jupiter hides the Edit/Delete controls
(`canDelete` when `role === "archive"`) and answers `DELETE` with 405.

## Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| Delete on jupiter | `DELETE /cameras/{id}/recordings` with an id list, the same request and response as the Pi's route (`{deleted, skipped}`). Saved clips are skipped | The frontend's existing delete hook and Edit mode work unchanged against it, and saved clips are never deleted, as on the Pi. |
| What delete does | For each id, in the threadpool: tombstone the clip (`index.prune(reason="user")`), delete its folder, then forward the same delete to the Pi as a best effort | The tombstone makes phase 4's ingest decline the clip if it is ever pushed again, and keeps the safety-net pull from copying it back while it still runs. The forward frees the Pi's copy. If the Pi is off, its copy goes in its own cleanup, and jupiter never re-copies it. |
| Delete racing an arriving clip | Every path that indexes a new clip, phase 4's ingest commit and the pull while it still runs, uses `ArchiveIndex.insert_unless_pruned`: one `INSERT … WHERE NOT EXISTS (SELECT 1 FROM pruned WHERE camera_id = ? AND id = ?)`. If nothing is inserted, the writer deletes the folder it just renamed into place. A tombstone always wins, with no saved exception | `upsert` clears tombstones and the sync reads its tombstone set once per run, so a recheck would leave a window between the check and the write. One statement leaves none. The pull's "re-copy if saved on the node" rule is what could still bring a deleted clip back, so it goes (phase 4 Task 1), and once phase 4 retires the pull, ingest is the only writer. |
| Which clips count as saved | The index's `saved` column, the effective flag: the Pi's value mirrored by the sync, or jupiter's own once a user saved or unsaved there (`saved_by_server`) | It's the same flag the list's star shows and `?saved=true` filters on, so what you see starred is exactly what Delete skips. The forwarded delete is then checked again by the Pi's own saved rule. |
| The "All cameras" feed | Edit mode works there too. The frontend groups the selected rows by `camera_id` and sends one delete per camera to that camera's prefix | Ids are only unique per camera, so a single delete at jupiter's root would be ambiguous. Grouping keeps the server API per camera. |
| The Pi's :8000 | No static frontend and no hub. `GET /` answers a one-line text page saying the camera is managed by jupiter. The routes jupiter uses stay: stream, stream/stop, snapshot, status, settings, recordings/start, resources, the recordings listing, video, thumbnail, detections and frames, plus `DELETE /recordings` and `POST /recordings/{id}/saved` for jupiter's forwards | A Pi becomes an API-only camera node. Nothing jupiter relays or pulls changes. |
| Hub mode | Removed from the Pi: the `cameras` block, `GET /cameras`, and `camera_registry`'s health checks at startup. jupiter's `config.json` is the only camera registry | Two registries invite drift, and jupiter is the hub. |
| Frontend | Drop the Pi-or-jupiter branching: `canDelete`, the local fallback camera, and the `role` gating on the dashboard. The "All cameras" card is always shown when there is more than one camera | There is one deployment target. jupiter's `/status` keeps `role: "archive"` for compatibility but nothing branches on it. |
| Deploy | `deploy.sh` builds the frontend once and stages it for jupiter only. Pis get code and `make update` with no frontend copy. `update.sh` loses the `dist.new` swap, and `frontend/*` stays in its restart-free list | Pis need no frontend build. A frontend-only change no longer restarts the Pis. |
| Pi `make run` / `make dev` | `make run` stops building the frontend, and `make dev` on a Pi runs only the backend | There's no UI there to build. |
| Frontend development | `make dev-server` on jupiter runs `catcam.server` on :8000 against a seeded fake archive (`backend/scripts/seed_dev_archive.py`: synthetic clips and thumbnails drawn by cv2, the real cameras' relays pointed at the Pis). Vite on :3000 uses it unchanged | Dev sessions can't read `/srv/catcam`, by design. The seed gives the UI real-shaped data with no footage. Relayed routes still reach the real Pis' stream and settings, which you view in your browser, as today. |
| Fallback when jupiter is down | None in the UI. The Pis keep recording, and `http://<pi>:8000/stream` still renders live MJPEG directly in a browser | That's the trade you chose. The raw stream is the emergency view. |
| Out of this change | The Pi's analyzer and `recordings.db` | The database becomes phase 4's upload queue, and removing the analyzer is a separate change. |

## Testing

- Server delete: deletes and tombstones, skips saved clips, forwards to the Pi (a fake Pi records
  it), still succeeds when the Pi is offline, refuses unknown cameras and bad ids. A deleted clip
  isn't re-copied by the next sync. A delete during a copy (a fake node that blocks mid-download)
  leaves the clip tombstoned and its folder absent.
- Pi app: `GET /` is the text page, unknown paths are 404, and every route jupiter relays or
  pulls still answers (one smoke test per route through `loopback_client`). `GET /cameras` is
  gone.
- Frontend: lint and build pass. Selecting rows across two cameras in the feed sends two deletes
  to the two prefixes (a hook-level test, or a manual check in the plan's rollout).
- `deploy.sh`/`update.sh`: `bash -n` passes, and a dry read confirms no frontend step for Pis.

## Rollout

This change ships inside phase 4 (`2026-10-29-jupiter-push-design.md`): step 1 is part of phase 4's
jupiter step and step 2 is part of its Pi deploy. Only the frontend clean-up (plan Task 2, minus
showing Delete) can go out earlier.

1. Merge, then `make update-jupiter BUILD=1`. jupiter's recordings lists gain Edit/Delete.
   Deleting a clip in the UI removes it from jupiter and from the Pi's listing (check with the
   Pi's `/recordings` JSON).
2. `make deploy` from the laptop. The Pis restart without a UI, and `http://venus:8000/` shows
   the text page. jupiter's cards, live view, Settings and Stats behave as before.
3. On the Pis, remove `frontend/dist` (`make update` leaves it; it is now unused) and the
   `cameras` block from any Pi `config.json` that has one. The Pi ignores it either way.

## Privacy

Unchanged. Deletion only removes footage, and tests use generated bytes.
