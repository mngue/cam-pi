# Backlog

## Planned

- **Manual record button** — Start a video clip on demand from the live feed toolbar (alongside pause and snapshot). User taps Record while viewing; backend records for `recording_duration` (same as motion clips), saves to `recordings/{timestamp}/`, runs detection analysis, and appears in the recording list. Should work in STREAMING mode (viewer connected); reject or queue if already RECORDING. Optional: capture current stream frame as thumbnail; label notification as manual (not motion). API sketch: `POST /recordings/start` → `{ id, timestamp }`; frontend shows recording-in-progress state until complete (poll `/status` or return when done). Mirror snapshot pattern in `LiveFeed.tsx` (`baseUrl`-aware).

## Future Features

- **WebRTC live streaming with audio** — Replace MJPEG with WebRTC via go2rtc for audio+video live feed. Requires always-on RTSP push from picamera2, a go2rtc sidecar service, and RTCPeerConnection in the frontend. ~300ms latency. No STUN/TURN needed on Tailscale.
- **Motion event log** — Lightweight log of motion events (timestamp + thumbnail) separate from full recordings. See activity patterns without scrubbing through videos.
- **Subject-aware notifications** — ntfy alerts filtered by detection result (e.g. cat only), with optional thumbnail attachment.
- **Night mode / IR toggle** — If using an IR camera module, toggle night vision from the UI.

## Enhancements

- **Motion zones / masks** — Ignore regions of the frame to reduce false triggers.
- **Quiet hours** — Suppress recording and/or notifications during configured times.
- **Health dashboard** — Disk, CPU temp, camera mode, and errors on a status panel (extend `/status`).
- **Re-analyze backlog** — Run subject detection on recordings captured before analysis existed.
- **Per-camera settings** — Edit each Pi’s settings from the hub when using multi-camera.

## Completed

- **Motion notifications** — ntfy.sh on recording start (settings: topic, cooldown, enable toggle).
- **Snapshot button** — `GET /snapshot` + toolbar in `LiveFeed.tsx`.
- **Configurable motion sensitivity** — `PATCH /settings` + settings modal (threshold, min area, duration, exposure).
- **Recording retention policy** — Auto-delete by age (`retention_days`) plus low-disk cleanup.
- **Motion thumbnails & detection** — Per-clip thumbnails, human/cat filters, detection panel in playback modal.
- **Multi-camera** — Camera registry (`cameras.json`), tabs, per-node `baseUrl`.
- **Recording list UX** — Pagination, infinite scroll, date range filter, themes.

## Bugs
