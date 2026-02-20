# Multi-Camera Support Design

**Date:** 2026-02-20
**Approach:** Frontend-Direct with Camera Registry

## Overview

Add support for multiple Raspberry Pi cameras on the same Tailscale network. Each Pi runs the existing backend independently. One Pi (the Pi 4) acts as the hub, serving the frontend and a camera registry. The frontend talks directly to each camera node over Tailscale — no proxying.

## Architecture

```
Browser
  ├── GET /cameras          → Hub Pi 4 (camera registry)
  ├── GET /stream           → Hub Pi 4 (local camera, relative URL)
  ├── GET /stream           → pi-catcam:8000 (remote, direct)
  ├── GET /recordings       → Hub Pi 4 (local)
  └── GET /recordings       → pi-catcam:8000 (remote, direct)
```

Each node is self-contained: own camera, state machine, recordings, disk management. The hub adds only a camera registry endpoint.

## Camera Registry

A JSON config file on the hub defines available cameras:

```json
[
  {"id": "pi-hub", "name": "pi-hub", "url": ""},
  {"id": "pi-catcam", "name": "pi-catcam", "url": "http://pi-catcam:8000"}
]
```

- `url: ""` = local camera (frontend uses relative URLs, same origin)
- Other entries use Tailscale hostname + port
- Hub exposes `GET /cameras` returning this list

## Backend Changes

1. **`GET /cameras`** — reads `cameras.json` and returns the list. Falls back to a single local-only entry if no config file exists (backward compatible).
2. **`GET /camera/info`** — returns node hostname/id for connectivity checks.
3. **`cameras.json`** — new config file in backend dir. Only needed on the hub.
4. CORS already allows `*`, so cross-origin requests from frontend to remote nodes work.

## Frontend Changes

1. **Camera tabs** — tab bar at the top showing all cameras, fetched from `GET /cameras`.
2. **Parameterized base URL** — LiveFeed, RecordingList, status polling accept a `baseUrl` prop.
   - Hub camera: `baseUrl = ""` (relative)
   - Remote camera: `baseUrl = "http://pi-catcam:8000"`
3. **Per-camera state** — each camera has independent streaming/status/recording state.
4. **Combined recordings** — recording list shows camera name, optional filter by camera.

## Layout

```
┌──────────────────────────────────┐
│  Cat Cam    [pi-hub] [pi-catcam] │  ← camera tabs
├──────────────────────────────────┤
│                                  │
│         Live Feed                │  ← selected camera
│                                  │
├──────────────────────────────────┤
│  Recordings  [All ▾]            │  ← camera filter
│  • 2026-02-20 14:30:05 (pi-hub) │
│  • 2026-02-20 14:28:12 (pi-cat) │
└──────────────────────────────────┘
```

## Deployment

1. Clone repo to Pi 4.
2. Create `cameras.json` on Pi 4 with both camera entries.
3. Run `./run.sh` on both Pis.
4. Access Pi 4's Tailscale IP for the unified UI.
5. The existing Pi continues to work standalone (no `cameras.json` = single-camera mode).

## Key Decisions

- **No proxy**: Frontend talks directly to each node over Tailscale. Avoids backend complexity and stream latency.
- **Local storage**: Each Pi stores its own recordings. No file transfer needed.
- **Backward compatible**: Without `cameras.json`, the app works exactly as before (single camera).
- **Hostnames as names**: Camera names come from Tailscale hostnames. No extra config needed.
