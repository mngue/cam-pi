# AGENTS.md

This file provides guidance to agents when working with code in this repository.

## Project Overview

Raspberry Pi security camera ("Cat Cam") with motion-triggered recording. FastAPI backend controls a picamera2 camera through a state machine, React frontend provides live MJPEG viewing and recording playback. Deployed as a systemd service, accessed remotely via Tailscale (no auth layer by design).

## Commands

### Run everything

```bash
make install-backend-pi   # On Raspberry Pi: apt camera bindings + uv venv with system site packages
bash scripts/run.sh                # Builds frontend, starts backend on :8000
SKIP_BUILD=1 bash scripts/run.sh   # Skip frontend build
```

### Frontend (React + Vite + TypeScript)

```bash
cd frontend && pnpm install    # Install deps
cd frontend && pnpm run dev    # Dev server with HMR (proxies API to :8000)
cd frontend && pnpm run build  # Production build to dist/
```

### Backend (Python + FastAPI)

```bash
cd backend && uv sync --dev
cd backend && uv run pytest -v
cd backend && uv run uvicorn main:app --host 0.0.0.0 --port 8000
```

### systemd service

```bash
bash scripts/install-service.sh     # Install & start service
bash scripts/uninstall-service.sh   # Remove service
bash scripts/logs.sh                # Tail service logs
```

Backend tests live in `backend/tests/` and run with `cd backend && uv run pytest -v`.

## Architecture

### State Machine (backend/state.py)

The core logic is a three-state machine in `CameraStateMachine`:

```
STREAMING ←→ MONITORING → RECORDING → STREAMING/MONITORING
```

- **STREAMING**: Active viewer connected, camera sends MJPEG frames
- **MONITORING**: No viewers, camera captures frames periodically for motion detection
- **RECORDING**: Motion detected, records 30-second H.264 MP4 to `backend/recordings/`

Transitions: viewer connects → STREAMING; 5s without viewers → MONITORING; motion detected → RECORDING; recording done → back based on viewer presence.

### Backend modules

- **main.py**: FastAPI app, API endpoints, serves built frontend from `frontend/dist/`
- **camera.py**: Picamera2 singleton wrapper — frame capture, MJPEG streaming, H.264 recording
- **motion.py**: OpenCV frame differencing (downscale to 320x240, Gaussian blur, threshold at 25.0 pixel diff / 0.5% area)
- **state.py**: State machine, viewer tracking, monitoring loop (daemon thread), disk space management (auto-deletes oldest recordings when <1GB free)

### Frontend components

- **App.tsx**: Root layout + modal video player
- **LiveFeed.tsx**: MJPEG `<img>` tag pointing at `/stream`, polls `/status` every 5s, 60s auto-timeout, notifies `/stream/stop` on pause
- **RecordingList.tsx**: Polls `/recordings` every 30s, multi-select with bulk delete

### API endpoints

| Endpoint           | Method | Purpose                                |
| ------------------ | ------ | -------------------------------------- |
| `/stream`          | GET    | MJPEG stream                           |
| `/stream/stop`     | POST   | Notify viewer disconnected             |
| `/status`          | GET    | Current mode + viewer/recording counts |
| `/recordings`      | GET    | List recordings with metadata          |
| `/recordings/{id}` | GET    | Stream MP4 file                        |
| `/recordings`      | DELETE | Delete recordings by ID list           |
| `/cameras`         | GET    | List configured camera nodes           |
| `/{path}`          | GET    | Serve frontend static files            |

### Dev proxy

Vite dev server proxies `/stream`, `/status`, `/recordings` to `http://localhost:8000`. Run backend and `pnpm run dev` simultaneously for frontend development with HMR.

## Key Configuration (in code, no config file)

- Camera resolution: 1024x768 @ 10fps (camera.py)
- Recording duration: 30s (state.py)
- Viewer timeout: 5s grace period (state.py)
- Motion thresholds: 25.0 pixel diff, 0.5% area (state.py)
- Min free disk: 1GB before auto-cleanup (state.py)
- Frontend stream timeout: 60s auto-pause (LiveFeed.tsx)
- Camera registry: `backend/cameras.json` (optional, single-camera fallback)

## Tech Stack

- **Backend**: Python 3.13, FastAPI, picamera2, OpenCV (headless), numpy, psutil
- **Frontend**: React 18, TypeScript, Vite
- **Deploy**: systemd on Raspberry Pi, Tailscale for remote access
