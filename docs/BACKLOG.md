# Backlog

## Future Features

- **WebRTC live streaming with audio** — Replace MJPEG with WebRTC via go2rtc for audio+video live feed. Requires always-on RTSP push from picamera2, a go2rtc sidecar service, and RTCPeerConnection in the frontend. ~300ms latency. No STUN/TURN needed on Tailscale.
- **Motion notifications** — Push notification (e.g. ntfy.sh or simple webhook) when a recording starts, so you know something's happening without checking the feed.
- **Motion event log** — Lightweight log of motion events (timestamp + thumbnail) separate from full recordings. See activity patterns without scrubbing through videos.
- **Snapshot button** — Save a still frame from the live feed with one click.
- **Night mode / IR toggle** — If using an IR camera module, toggle night vision from the UI.

## Enhancements

- **Configurable motion sensitivity** — Adjust detection thresholds from the UI instead of redeploying. Useful for false triggers from shadows/lighting changes.
- **Recording retention policy** — Auto-delete recordings older than N days, not just on low disk space.

## Bugs
