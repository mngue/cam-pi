# Cat Cam Security Camera Design

## Overview

A web-based security camera system for monitoring a cat during a 24-hour absence. Provides live streaming when viewing and motion-triggered recording when not.

## Context

- **Hardware**: Raspberry Pi with PiCamera (picamera2)
- **Network**: Accessed via Tailscale from phone
- **Use case**: Short-term cat monitoring with occasional check-ins

## Requirements

- Live video feed viewable from phone browser
- Motion-detected 30-second recordings when not viewing
- Web UI to browse and play back recordings
- No authentication (Tailscale provides network security)
- Manual video management (no auto-deletion)

## Architecture

```
┌─────────────────┐         ┌─────────────────┐
│  React Frontend │◄───────►│  FastAPI Backend │
│  (Vite + TS)    │  HTTP   │  (Python)        │
└─────────────────┘         └────────┬─────────┘
                                     │
                            ┌────────▼─────────┐
                            │    picamera2     │
                            │  Camera Control  │
                            └────────┬─────────┘
                                     │
                            ┌────────▼─────────┐
                            │  Local Storage   │
                            │  ./recordings/   │
                            └──────────────────┘
```

### Stack

- **Backend**: Python 3.13, FastAPI, picamera2
- **Frontend**: React, TypeScript, Vite
- **Storage**: Local filesystem `./recordings/`

## API Design

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/stream` | GET | MJPEG live feed (long-lived connection) |
| `/recordings` | GET | List recordings `[{filename, timestamp, size}]` |
| `/recordings/:id` | GET | Stream/download specific video |
| `/status` | GET | Current mode, recording count |

## Streaming Approach

**MJPEG over HTTP**
- Frames served as multipart JPEG stream
- Resolution: 720p
- Framerate: ~20 fps
- Plays directly in `<img>` tag, no player needed
- Low latency (~100-200ms)

## State Machine

```
                    ┌──────────────┐
     viewer         │              │  no viewer
     connects       │   STREAMING  │◄─────────────┐
        ┌──────────►│   (live)     │              │
        │           └──────────────┘              │
        │                  │                      │
        │                  │ no viewers for 5s    │
        │                  ▼                      │
        │           ┌──────────────┐              │
        │           │  MONITORING  │──────────────┤
        │           │ (detecting)  │              │
        │           └──────┬───────┘              │
        │                  │ motion!              │
        │                  ▼                      │
        │           ┌──────────────┐              │
        └───────────│  RECORDING   │──────────────┘
                    │  (30 secs)   │ done recording
                    └──────────────┘
```

### Presence Detection

- Backend tracks active `/stream` connections
- When last viewer disconnects, 5-second grace period before switching to motion detection
- If viewer connects during recording, recording completes then switches to streaming

## Motion Detection

- Compare consecutive frames using pixel difference
- Threshold-based detection (reasonable defaults)
- On trigger: record 30 seconds to MP4 (H.264)
- Filename format: `2026-02-18_14-30-45.mp4`

## Frontend UI

```
┌─────────────────────────────────────┐
│  Cat Cam                  ● Live    │  ← Header + status
├─────────────────────────────────────┤
│                                     │
│         [Live Video Feed]           │  ← MJPEG stream
│            720p ~20fps              │
│                                     │
├─────────────────────────────────────┤
│  Recordings                         │
│  ┌─────────────────────────────────┐│
│  │ 📹 2:30 PM - 14s ago        ▶ ││
│  │ 📹 1:45 PM - 59m ago        ▶ ││
│  └─────────────────────────────────┘│
└─────────────────────────────────────┘
```

- Live feed always visible at top
- Recording list sorted newest-first
- Click to play in modal
- Auto-refresh list every 30 seconds

## Project Structure

```
security-camera/
├── backend/
│   ├── main.py          # FastAPI app, endpoints
│   ├── camera.py        # picamera2 wrapper
│   ├── motion.py        # Motion detection logic
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── components/
│   │   │   ├── LiveFeed.tsx
│   │   │   ├── RecordingList.tsx
│   │   │   └── VideoPlayer.tsx
│   │   └── main.tsx
│   ├── index.html
│   └── package.json
├── recordings/          # Video storage (gitignored)
└── docs/
    └── plans/
```

## Configuration

Defaults (adjustable in code):
- Resolution: 1280x720
- Framerate: 20 fps
- Recording duration: 30 seconds
- Presence timeout: 5 seconds
- Motion sensitivity: TBD during implementation

## Non-Goals

- Authentication (Tailscale handles this)
- Automatic video cleanup
- Multiple camera support
- Audio recording
- Cloud storage
