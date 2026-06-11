# Backlog

Cat Cam backlog, grouped by likely value and implementation area. Items here are intentionally short; each feature should get a focused design/plan before implementation.

## Next Candidates

These are good near-term candidates because they improve day-to-day usefulness while paying down state/API debt.

1. **Recording trigger labels**
   - Store whether each clip was triggered by `motion`, `manual`, or a future trigger type.
   - Show the trigger in the recording list, playback modal, notifications, and DB metadata.
   - Useful foundation for manual recordings, schedules, and analytics.

2. **Toast feedback**
   - Show lightweight UI feedback for recording started, snapshot saved, delete complete/failed, and camera connection errors.
   - Centralize frontend fetch error handling enough that users get clear feedback instead of silent console errors.

3. **Camera health dashboard**
   - Extend status/diagnostics with disk free, CPU temp, backend uptime, current mode, viewer count, audio availability, last recording time, and recent errors.
   - Show this as a compact status panel in the UI.

4. **Recording job state model**
   - Make active recording a first-class job with id, trigger, started_at, duration, status, and error.
   - Use it for manual recording progress, duplicate-start handling, future stop/extend controls, and better API responses.

5. **Backend route cleanup**
   - Split `main.py` into routers for streaming, recordings, settings, cameras, and health.
   - Add Pydantic request/response models where the API currently returns raw dicts/lists.

## Product Features

- **Manual stop / extend recording** — While a clip is recording, allow Stop or Add 30s instead of waiting for the configured duration.
- **Hub camera status cards** — In multi-camera mode, show each node's online/offline state, mode, disk space, and last clip.
- **Better notification content** — Include camera name, trigger type, thumbnail, and recording link in ntfy messages.
- **Subject-aware notifications** — Alert only for selected detection results, such as cat-only or human-only notifications.
- **Event timeline view** — Group recordings by hour/day with density markers to make busy days easier to scan.
- **Motion event log** — Store lightweight motion events with timestamp and thumbnail separate from full recordings.
- **Detection confidence filters** — Filter recordings by subject and confidence threshold.
- **Motion zones / masks** — Ignore regions of the frame to reduce false triggers.
- **Schedules / quiet hours** — Suppress notifications and optionally recording during configured time windows.
- **Snapshot gallery** — Keep manually captured snapshots in the app instead of only downloading them.
- **Clip favorites / notes** — Star important clips and optionally add a short label.
- **Per-camera settings** — Edit each Pi's settings from the hub when using multi-camera.
- **Re-analyze backlog** — Run subject detection on recordings captured before analysis existed.
- **Night mode / IR toggle** — If using an IR camera module, toggle night vision from the UI.
- **WebRTC live streaming with audio** — Replace MJPEG with WebRTC via go2rtc for audio+video live feed. Requires always-on RTSP push from picamera2, a go2rtc sidecar service, and RTCPeerConnection in the frontend. No STUN/TURN needed on Tailscale.

## Reliability And Ops

- **Camera recovery watchdog** — If Picamera2 or the encoder gets stuck, attempt a controlled restart and expose the last recovery in status.
- **Startup self-check endpoint** — Add `/health` or `/diagnostics` to validate camera, FFmpeg, arecord, DB, recordings dir, and optional models.
- **Disk policy visibility** — Show retention policy, free space, and oldest-delete behavior in settings/status.
- **Structured event logging** — Standardize logs for state transitions, recording start/end/failure, cleanup, camera health, and analysis.
- **Audio diagnostics** — Expose whether the ALSA device exists, whether the audio ring buffer is active, and whether a clip actually got audio.
- **Background analysis queue** — Replace ad hoc analysis threads with a small queue, retry/error tracking, and analysis status.
- **Graceful shutdown for active recording** — On service stop, wait for or safely finalize an in-progress clip.
- **Config backup/export** — Add a simple script or endpoint to export settings and `cameras.json`.

## Frontend Polish

- **Live feed overlay** — Show camera name, timestamp, current mode, and REC state over the video.
- **Recording player upgrades** — Add previous/next clip controls, quick delete/favorite, and detection frame shortcuts.
- **Richer empty/loading states** — Distinguish no backend, no camera, no recordings, and filtered-empty states.
- **Responsive camera tabs** — Make multi-camera tabs scroll or collapse cleanly on mobile.
- **Settings layout cleanup** — Split settings into sections or tabs: Recording, Motion, Notifications, System.
- **Keyboard/accessibility pass** — Add clearer labels for icon buttons, focus order, modal escape handling, and reduced-motion consideration.
- **CSS organization** — Split `index.css` into logical files or sections once styling grows further.

## Backend Tech Debt

- **Camera/state interface boundary** — Define a narrow camera interface so state-machine tests do not need broad module monkeypatching.
- **Thread lifecycle tracking** — Track monitor, recording, and analysis threads consistently for shutdown, tests, and diagnostics.
- **Recording metadata schema** — Store trigger type, duration, pre-roll, analysis status, error, and camera id in SQLite.
- **Path/config centralization** — Centralize recordings dir, DB path, cameras file, audio device, and model paths.
- **Frontend API client** — Centralize fetch/error handling instead of scattering `fetch()` calls across components.

## Completed

- **Manual record button** — `POST /recordings/start` plus REC control in the live feed toolbar.
- **Motion notifications** — ntfy.sh on recording start (settings: topic, cooldown, enable toggle).
- **Snapshot button** — `GET /snapshot` plus toolbar in `LiveFeed.tsx`.
- **Configurable motion sensitivity** — `PATCH /settings` plus settings modal for threshold, min area, duration, and exposure.
- **Recording retention policy** — Auto-delete by age (`retention_days`) plus low-disk cleanup.
- **Motion thumbnails and detection** — Per-clip thumbnails, human/cat filters, and detection panel in playback modal.
- **Multi-camera UI** — Camera registry (`cameras.json`), tabs, and per-node `baseUrl`.
- **Recording list UX** — Pagination, infinite scroll, date range filter, and themes.
- **Security-console UI refresh** — Richer dark theme, polished live feed, recording cards, modals, and mobile alignment.

## Bugs

- Empty for now. Add reproducible bugs here with observed behavior, expected behavior, and likely owner area.
