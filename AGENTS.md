# AGENTS.md

This file provides guidance to agents when working with code in this repository.

## Project Overview

Raspberry Pi security camera ("Cat Cam") with motion-triggered recording. FastAPI backend controls a picamera2 camera through a state machine, React frontend provides live MJPEG viewing and recording playback. Motion clips include configurable video/audio pre-roll. Deployed as a systemd service, accessed remotely via Tailscale. There is no password; access control is a network-level IP allowlist in front of every route (see Access control).

## Commands

### Run everything

```bash
make install-backend-pi   # On Raspberry Pi: apt camera bindings + uv venv with system site packages
make run                  # Builds frontend, starts full app on :8000
make run-no-build         # Starts full app without rebuilding frontend
make dev                  # Starts backend and frontend dev servers
```

### Frontend (React + Vite + TypeScript)

```bash
cd frontend && pnpm install    # Install deps
cd frontend && pnpm run dev    # Dev server with HMR on :3000 (no proxy; see Dev server)
cd frontend && pnpm run build  # Production build to dist/
cd frontend && pnpm run lint   # ESLint (make lint also runs the Prettier check)
cd frontend && pnpm run format # Prettier, with Tailwind class sorting; skips shadcn's src/components/ui
```

### Backend (Python + FastAPI)

```bash
cd backend && uv sync --dev
cd backend && uv run pytest -v
cd backend && uv run uvicorn catcam.app:app --host 0.0.0.0 --port 8000
```

### Deploy (from the laptop)

```bash
make deploy                   # Build the frontend once, update every Pi in DEPLOY_HOSTS
make deploy HOSTS=officepi    # Update just one (or a quoted list)
make setup-pi HOST=newpi      # Bootstrap a new camera Pi, then deploy to it
```

The laptop is the build machine. `scripts/deploy.sh` refuses unless `HEAD` is a clean `origin/main`,
builds `frontend/dist` locally, rsyncs it to each Pi as `frontend/dist.new`, and runs the `make update` steps
there over SSH, one Pi at a time, then prints a result line per host. The Pis need no Node or pnpm.

`make update` (on a Pi) runs `git pull --ff-only`, then the freshly pulled `scripts/update.sh`, which
does only what the change needs: `make install-apt` if `APT_PACKAGES` changed, `uv sync`, the unit
rewrite if `install-service.sh` changed, and the `dist.new` swap (discarded when identical). It waits
for any recording in progress to finish before `systemctl restart` (restarting kills FFmpeg mid-clip),
gives up without restarting after 5 minutes, and checks `/status` answers afterwards. When every pulled
path is one the service never reads (`restart_free` in `update.sh`: docs, tests, frontend source,
deploy tooling), it skips the restart; add a path there only if the running service cannot read it.

Every Pi keeps the repo at `~/dev/cam-pi`; deploy relies on that fixed path.
`scripts/setup-pi.sh` is idempotent, never touches data, and downloads the YOLO model (`make download-models`). The repo is private, so a new Pi needs its
own GitHub deploy key; setup generates one and prints it when the clone fails.

### systemd service

```bash
make svc-start            # First-time install on a Pi: deps and service (setup-pi runs the same steps)
make svc-stop             # Stop and remove service
make logs                 # Tail service logs
```

Backend tests live in `backend/tests/` and run with `cd backend && uv run pytest -v`.

### Agent permissions

`.claude/settings.json` denies the Read tool on `backend/recordings/**` and on video, audio and image files (`*.mp4`, `*.h264`, `*.wav`, `*.jpg`, `*.jpeg`, `*.heic`) anywhere in the repo. Those are private camera footage. Work with them through metadata (`recordings.db`, `/recordings`, `ffprobe`) rather than opening them.

## Architecture

Every Pi runs the same app shape: FastAPI backend, camera API, recordings API,
and the built React frontend. A Pi with an empty `cameras` array in `backend/config.json` behaves as a
single-camera node. A Pi with one or more entries in the `cameras` array behaves as the hub UI and
lists the configured camera nodes. There is no separate camera-only deployment
path.

### State Machine (`backend/catcam/state/machine.py`)

The core logic is a three-state machine in `CameraStateMachine`:

```
STREAMING ←→ MONITORING → RECORDING → STREAMING/MONITORING
```

- **STREAMING**: Active viewer connected, camera sends MJPEG frames while the monitoring pipeline can stay warm for motion detection/pre-roll
- **MONITORING**: No viewers, camera remains running for motion sampling and maintains circular video/audio pre-roll buffers when enabled
- **RECORDING**: Motion detected, writes an event MP4 under `backend/recordings/{timestamp}/`

Transitions: viewer connects → STREAMING; 5s without viewers → MONITORING; motion detected → RECORDING; recording done → back based on viewer presence. Viewers are counted by the `/stream` generator itself (`viewer_connected` on open, `viewer_disconnected` in its `finally`, `viewer_heartbeat` per frame); if 30s pass with viewers counted but no heartbeat (`streaming_timeout`), the count is reset to 0 as stale and the state drops to MONITORING.

Motion detection runs in both STREAMING and MONITORING. The monitor loop calls `camera.start_monitoring_pipeline(settings.pre_record_seconds)` before sampling frames so the pre-roll buffers are already warm when motion triggers.

### Backend modules

- **catcam/app.py**: FastAPI app entrypoint, lifespan hooks, route registration
- **catcam/api/static.py**: Serves the built frontend from `frontend/dist/` (`/assets` mount plus the `/{path}` catch-all)
- **catcam/api/range_response.py**: HTTP Range responses for MP4 playback
- **catcam/api/routes/**: API endpoints for streaming, status, recordings, settings, cameras, and resource monitoring
- **catcam/api/middleware.py**: IP allowlist in front of every route (see Access control)
- **catcam/config/**: `settings.py` (below), `store.py` (`config.json`, see Key Configuration), `camera_registry.py` (the `cameras` block and hub-to-node health checks over httpx), `export.py` (`make export-config`)
- **catcam/monitoring/health.py**, **resources.py**, **resource_repository.py**: Health reported by `/status`, and resource sampling/history behind `/resources/*`
- **catcam/state/notifications.py**: ntfy.sh motion notifications (`ntfy_topic`, `notification_cooldown`)
- **catcam/camera/**: Picamera2 singleton wrapper, camera hardware setup, JPEG capture/MJPEG streaming, circular H.264 video pre-roll, rolling PCM audio pre-roll via `arecord`, and FFmpeg MP4 muxing
- **catcam/monitoring/motion.py**: OpenCV frame differencing (downscale to 320x240, Gaussian blur, threshold at 25.0 pixel diff / 0.5% area). Changes inside `motion_ignore_zones` (normalized `{x, y, w, h}` rectangles, max 20, validated in `settings.py` on PATCH and on load) are blacked out of both frames before the blur (masking only after it lets the 21px kernel smear in-zone motion across the zone edge) and out of the thresholded diff; the min-area percentage stays relative to the whole frame, so masking does not change how large a subject must be elsewhere. The mask is cached until the zones change
- **catcam/monitoring/detection.py**: YOLO11n person/cat detector behind two backends that share one `_postprocess`. `get_detector()` tries `_EdgeTpuBackend` (Coral USB Accelerator, int8 TFLite, 640 input by default, through `ai-edge-litert` + `libedgetpu.so.1`) and falls back to `_OnnxBackend` (640 float ONNX on the CPU) on any failure, logging why. There is no setting for this; plugging in the Coral and restarting is the switch. `warm_detector()` loads it in the background at startup so `/status` can report `inference_backend`
- **catcam/state/machine.py**: State machine, viewer tracking, monitoring loop (daemon thread), recording orchestration, and disk space management (auto-deletes oldest recordings when <1GB free, never saved ones)
- **catcam/recordings/analyzer.py**: Post-recording analysis — samples frames from the finished clip, runs the subject detector, persists detections, promotes the thumbnail, and refreshes the stored size
- **catcam/recordings/repository.py**: SQLite recording index used for listing/filtering recordings and metadata
- **catcam/config/settings.py**: Persistent settings model and defaults

### Recording pipeline

- Camera is configured for a YUV420 main stream at the selected resolution/framerate.
- Monitoring starts a Picamera2 `H264Encoder(repeat=True, iperiod=framerate)` into `CircularOutput2` for video pre-roll.
- If `resolve_audio_device()` finds an ALSA capture device, `AudioRingBuffer` starts `arecord` on it and keeps raw 48kHz mono PCM for the pre-roll/post-trigger window.
- On motion, `record_with_preroll()` opens an FFmpeg MP4 output for the circular video buffer, waits only the post-trigger recording duration, closes the video output, snapshots `pre_record_seconds + recording_duration` of audio, writes a temporary WAV, then muxes audio into the MP4 with FFmpeg.
- Every recording path ends in `_finalize_mp4()`, which remuxes the file with `-movflags +faststart` so the moov atom precedes the media data. Without it players must download the whole clip before the first frame decodes. Audio muxing and faststart share one FFmpeg pass; with no pre-roll PCM it is a plain `-c copy` remux that preserves any live ALSA audio. This runs as a separate `subprocess.run` rather than as a flag on the live recording command, because `+faststart` rewrites the file when FFmpeg exits and picamera2 may terminate that process mid-rewrite.
- If `pre_record_seconds` is 0, recording uses the direct `H264Encoder` + FFmpeg path with live ALSA audio when available.
- Pre-roll audio buffering is separate from the Picamera2 encoder; do not re-enable encoder/PyAV audio for the circular video path.
- After a recording is written, `catcam/recordings/analyzer.py` samples 10 frames and promotes the most representative one over `thumbnail.jpg`, replacing the motion trigger frame. Ranking lives in `catcam/recordings/thumbnails.py`: highest cat/person prominence (confidence × √box area) wins, ties and detection-free clips fall back to sharpness (Laplacian variance). The existing trigger `thumbnail.jpg` competes as an extra candidate (scored on sharpness only; the detector is not re-run on it), so promotion can never make a thumbnail worse — when it wins, nothing is written. The winning bytes go to `thumbnail.jpg.tmp` in the same directory and are `os.replace()`d into place so a concurrent thumbnail request never sees a truncated JPEG. If analysis cannot run, the trigger frame stays.
- The frontend appends `?v=0`/`?v=1` keyed on the recording's `analyzed` flag (`recordingThumbnailUrl` in `frontend/src/api/mediaUrls.ts`) so an already-open recording list picks up the promoted image instead of showing the trigger frame until a reload. Because that key changes the URL exactly once, the bytes behind any one URL never change, so the thumbnail and detection-frame routes send `Cache-Control: public, max-age=31536000, immutable` (`IMMUTABLE_CACHE` in `catcam/api/routes/recordings.py`). Do not put `no-cache` back without also removing the `?v=` key — together they cost a revalidation round trip per thumbnail per page load and buy nothing.
- Thumbnails are served in two sizes. `thumbnail.jpg` is the full-resolution frame (~1920px wide) and stays that way because promotion ranks it on Laplacian variance, which is scale-dependent — downscaling it in place would silently change how the trigger frame competes for its own slot. `thumbnail_sm.jpg` is a 320px-wide q80 derivative written by `write_small_thumbnail()` at both sites that write a thumbnail (the motion trigger in `state/machine.py`, the promotion in `recordings/analyzer.py`), and is the only one the route serves — the list paints an 80px box, so the full frame is ~500x the pixels ever drawn. The route falls back to `thumbnail.jpg` when the small copy is missing, which is what keeps pre-existing recordings rendering. Both writes go through a `.tmp` file and `os.replace()`, and a promotion whose small write fails deletes the stale copy rather than leaving the list pinned to the frame that was just replaced.
- The detection strip in `ClipPlaybackModal.tsx` is deferred until the `<video>` fires `canplay` (or `onError`), so a few MB of annotated frames do not race the video's first bytes for the Pi's uplink. List thumbnails and strip frames are both `loading="lazy"`.

### Frontend components

- **App.tsx**: Root layout and hash routing (`hooks/useHashRoute.ts`): `#/` is the camera dashboard, `#/camera/<id>` one camera's view, so Back returns to the dashboard. Nothing streams until a camera is opened. The camera view has a back button, Stats and settings in the header; its Live/Recordings `Tabs` row also holds a local-time clock (its own `Clock` component, so the per-second tick re-renders only itself) and the mode chip, which polls `/status` every 5s (it shares LiveFeed's query key, so it effectively refreshes every 2s on the Live tab) and stays visible while browsing recordings. `CameraView` is keyed by camera id, so switching cameras resets to Live. Views render conditionally rather than through `TabsContent` so an inactive `LiveFeed` unmounts and closes its MJPEG connection
- **CameraDashboard.tsx**: Landing grid of camera cards, shown even with one camera. Each card shows the newest recording's small thumbnail (`/recordings?limit=1`, falling back to one `/snapshot` when there are none, never `/stream`), cat/person badges, the mode dot (`/status` every 10s, "offline" on error) and "Last motion …", and "Cat …" from the newest cat clip; the whole card links to `#/camera/<id>`. Above the grid, `LastSeenBanner` shows the newest cat clip across all cameras and opens it in `ClipPlaybackModal` on the dashboard. Cards and banner share one `/recordings?subject=cat&limit=1` query per camera (`hooks/useLastCatSighting.ts`), plain rather than infinite so the banner can `useQueries` it
- **ClipPlaybackModal.tsx**: Recording playback `Dialog` with the save star, the detection strip and a nested frame-preview `Dialog` (Escape closes the preview first)
- **LiveFeed.tsx**: MJPEG `<img>` tag pointing at `/stream` with nothing overlaid on the video (camera name, time and recording state live outside it), polls `/status` every 2s, 60s auto-timeout (`streamTimeout`, stored in `localStorage` as `stream_timeout` and edited in Settings); pause just blanks the `<img>` `src`, which closes the connection and lets the backend's stream generator release the viewer (`cameraApi.stopStream` exists but nothing calls it); below the video: pause, snapshot (`/snapshot`) and manual REC (`POST /recordings/start`)
- **RecordingList.tsx**: Polls `/recordings` every 30s, multi-select with bulk delete, a save star on every row and a Saved filter. Saved rows have a disabled checkbox. `SaveToggle.tsx` is the star shared with `ClipPlaybackModal`; `useSetRecordingSaved` flips it optimistically across every cached `/recordings` query
- **HealthModal.tsx**: The Stats dialog — `/status` health every 5s plus `/resources/summary` and `/resources/daily-report` every 60s, and recent errors
- **SubjectBadge.tsx**: Cat/person badge for a recording's detections
- **SettingsModal.tsx**: Edits backend settings including pre-record seconds, recording duration, motion thresholds, ignore zones, notifications, and exposure. Settings belong to the node at `baseUrl`, so ignore zones are per camera
- **MotionZonesEditor.tsx**: Draws motion ignore zones by dragging on one `/snapshot` frame (sized to its real aspect ratio so zones line up with the detection frame); × removes a zone
- **DateRangePicker.tsx**: Wraps shadcn `Calendar mode="range"`; keeps the `from`/`to` string contract where `to` is the exclusive 00:00 bound of the day after the selected end. `RecordingList` lazy-loads it so react-day-picker and date-fns stay out of the initial bundle
- Styling: Tailwind utilities only, shadcn dark with a softened slate palette lifted off near-black and faintly teal-tinted (hue ~200–220), with teal (`--primary`, hue ~188) as the one accent color: primary buttons, focus rings, the active camera tab, card hover, and a faint radial glow on `body` (`<html class="dark">`, no theme toggle). The only custom tokens are `--status-live` / `--status-monitoring` / `--status-recording` in `src/index.css`; `lib/status.ts` maps modes to their dot classes

### API endpoints

| Endpoint           | Method | Purpose                                |
| ------------------ | ------ | -------------------------------------- |
| `/stream`          | GET    | MJPEG stream                           |
| `/stream/stop`     | POST   | Notify viewer disconnected             |
| `/snapshot`        | GET    | Single JPEG frame                      |
| `/status`          | GET    | Mode, viewer/recording counts, health, inference backend |
| `/resources/summary` | GET  | Resource usage summary for the Stats dialog |
| `/resources/daily-report` | GET | Daily resource report           |
| `/recordings`      | GET    | List recordings with metadata          |
| `/recordings/start` | POST  | Start a manual recording (409 if one is running) |
| `/recordings/{id}` | GET    | Stream MP4 file                        |
| `/recordings/{id}/thumbnail` | GET | Small thumbnail (immutable cache) |
| `/recordings/{id}/detections` | GET | Detections from post-recording analysis |
| `/recordings/{id}/frames/{filename}` | GET | Annotated detection frame |
| `/recordings`      | DELETE | Delete recordings by ID list; saved IDs are skipped and returned as `skipped` |
| `/recordings/{id}/saved` | POST | Save or unsave a recording (`{"saved": bool}`); `GET /recordings?saved=true` filters to them |
| `/settings`        | GET    | Read backend settings                  |
| `/settings`        | PATCH  | Update backend settings                |
| `/cameras`         | GET    | List configured camera nodes           |
| `/{path}`          | GET    | Serve frontend static files            |

### Access control

There is no password. `IPAllowlistMiddleware` (`catcam/api/middleware.py`) rejects any request
whose peer address falls outside the allowlist with a bare `403`:

- `100.64.0.0/10` and `fd7a:115c:a1e0::/48` — Tailscale's IPv4 (CGNAT) and IPv6 ranges
- `127.0.0.0/8` and `::1/128` — loopback, which is what makes local dev and SSH tunnels work
- Anything in `CATCAM_ALLOWED_NETWORKS` (comma-separated CIDRs or bare addresses)

The check uses the real ASGI peer address and deliberately ignores `X-Forwarded-For`. Nothing
proxies this app, so a forwarded header could only ever be a spoof. If a reverse proxy is ever
put in front (Tailscale Serve, nginx), this middleware must be revisited — every request would
then arrive from `127.0.0.1` and the allowlist would stop discriminating.

Private LAN ranges are **not** allowed by default. uvicorn binds `0.0.0.0:8000`, so without the
allowlist the port is open to the whole home network; with no password, allowing those ranges
would give every device on it full access, including recording deletion. Use
`CATCAM_ALLOWED_NETWORKS=192.168.1.0/24` for a temporary exception.

`TestClient` sets the peer address to the string `"testclient"`, which the allowlist rejects, so
route tests must use `tests/helpers.py:loopback_client` (or `client_at` for a specific address).

### Dev server

There is **no Vite proxy**, despite the two servers. In dev, `App.tsx` builds the API base as
`http://${window.location.hostname}:8000`, so the browser talks to the backend directly and Vite
(port 3000) only serves the JS. Both ports must therefore be reachable from the browser.

Since the camera hardware only exists on the Pi, run both dev servers there (`make dev`) and
reach them from a laptop one of two ways:

```bash
# SSH tunnel - works even with Tailscale down, backend sees 127.0.0.1
ssh -L 3000:localhost:3000 -L 8000:localhost:8000 michael@pi4cam
# then browse http://localhost:3000
```

Forward **both** ports: loading the page from `localhost:3000` makes the API base
`http://localhost:8000`, which needs the second tunnel. HMR works because the port matches.

Alternatively browse `http://<pi-tailscale-name>:3000` directly, which puts both the page and the
API calls on the tailnet. That requires the hostname to resolve to the Pi's `100.x` address
rather than a LAN one, and the host must be listed in `server.allowedHosts` in `vite.config.ts`.

## Key Configuration

- Camera resolution: derived from sensor mode unless explicitly passed, capped at 1920px wide (`MAX_OUTPUT_WIDTH`); 20fps default (`Camera(framerate=20)`). The MJPEG stream is software JPEG encoding and lands around 12fps on a Pi 4, and needs ~30 Mbit/s, so a weak 2.4 GHz Wi-Fi link shows up as a low stream frame rate before anything else
- Camera video format: YUV420 main stream (`catcam/camera/`)
- Recording duration: 30s default, configurable in settings
- Pre-record duration: 5s default, configurable in settings
- Audio device: auto-detected — `resolve_audio_device()` takes the first capture device from `arecord -l` (cached 30s, so a hot-plugged mic is picked up without a restart), since USB card numbers depend on probe order. It returns `plughw:N,M`, not `hw:`: both paths ask for 48kHz mono, and stereo-only mics (a Blue Yeti) refuse that on raw `hw:` instead of converting. Pre-roll audio uses an `arecord` PCM ring buffer, direct recordings use FFmpeg ALSA input (`catcam/camera/`)
- Config file: `backend/config.json` holds everything an operator sets — `cameras` (empty means single-camera node) and `settings` (the flat keys the Settings modal edits). Git-ignored, written mode 600, owned by the app: the whole file is rewritten on Save, so comments do not survive. Managed by `catcam/config/store.py`, the only module that touches it. Writes go through a unique mode 600 temp file, fsync, then rename; unknown top-level keys survive a load/save round trip. A `config.json` that cannot be read or parsed is moved to `config.json.corrupt` (loudly logged) before the app rewrites it from defaults, so the camera registry stays recoverable. `store.load(migrate=False)` reads without triggering the migration — what `make export-config` uses
- Access control: `IPAllowlistMiddleware` (`catcam/api/middleware.py`) guards every route, including the frontend. Tailscale ranges plus loopback; extend with `CATCAM_ALLOWED_NETWORKS`. Not stored in `config.json` — there is nothing per-node to configure. See Access control
- Camera registry: lives in `config.json`'s `cameras` block; node URLs must use tailnet addresses so hub-to-node health checks pass the allowlist
- Legacy `settings.json` and `cameras.json` are folded into `config.json` on first start and renamed `*.migrated`. The migration runs only when `config.json` is absent, and a module-level lock serializes it against concurrent loads and saves so two startup threads cannot both run it. An `auth` block from a pre-allowlist `config.json` is carried through untouched by the unknown-key passthrough, but nothing reads it — delete it by hand if you want the stale password gone
- Other settings keys: `motion_detection_enabled`, `ntfy_topic` (falls back to the `NTFY_TOPIC` env var), `notification_cooldown` (300s), `daily_resource_report_enabled` / `daily_resource_report_time`, and `detection_confidence` (0.5). Ranges are in `VALIDATION_RANGES` in `settings.py`. `detection_confidence` has no control in the Settings modal and is read only when the detector singleton is created, so changing it needs a restart
- Inference: `inference_enabled` (default on) gates the post-recording analyzer entirely — when off, no analyzer thread starts, the trigger frame stays as the thumbnail and `analyzed` stays false
- Coral Edge TPU: `make install-coral` installs feranick's `libedgetpu1-std` build for the running Debian release (Google's apt repo stops at bullseye), adds the user to `plugdev`, and syncs the optional `coral` uv group. After that, every `make` sync keeps the group (`CORAL_GROUP` in the `Makefile`), because a plain `uv sync` would uninstall it. `ai-edge-litert` resolves against the numpy 1.26 pin by building `ml-dtypes` 0.4.1 from source once (~2 min on a Pi 4). The model `backend/models/yolo11n_full_integer_quant_edgetpu.tflite` has no prebuilt download, because `edgetpu_compiler` is x86-only. `scripts/export_edgetpu_model.sh` builds it in an amd64 container, and the `Export Edge TPU model` GitHub workflow runs that script and uploads the file as an artifact: `gh run download <run-id> -n yolo11n-edgetpu -D backend/models`. The script exports at 640 by default (`IMGSZ=320` for the smaller model). At 320 the whole network maps to the TPU (~100 ms/frame vs ~600 ms on CPU) but distant people shrink to a few pixels and get missed. At 640, the attention block's transpose exceeds an Edge TPU size limit, so only 134 of 478 ops run on the TPU and the rest run as int8 TFLite on the Pi's CPU
- Time zones: recording timestamps are stored as naive Pi-local `YYYY-MM-DD HH:MM:SS` (they sort as text). `catcam/recordings/timestamps.py` attaches the Pi's UTC offset on the way out (`/recordings`, `/status` health) and converts offset-aware `before`/`after` bounds back to Pi-local on the way in, so the frontend parses every timestamp with `parseTimestamp` (`lib/format.ts`) and shows it in the browser's zone. Date filters are sent as `toISOString()` instants
- Saved recordings: `recordings.saved` is a flag the user sets, and a saved recording is never deleted by the manual bulk delete, the low-disk cleanup or `retention_days` (`_free_disk_space` and `delete_recordings` in `state/machine.py` both skip `db.saved_ids()`). If only saved recordings remain while disk is low, it logs a warning and frees nothing, so a disk full of saved clips stops new recordings from being freed room. `repository._migrate()` adds the column to a DB created before it existed. The flag lives only in the DB, so `index_recordings.py --rebuild` carries it across, but deleting `recordings.db` by hand loses it
- Recording DB: `backend/recordings.db`; use `uv run python scripts/index_recordings.py` (from `backend/`, like the two scripts below) to rebuild from existing recording directories
- Recordings written before the faststart fix still have moov at the end; convert them in place with `uv run python scripts/faststart_recordings.py` (idempotent, `--dry-run` to preview)
- Recordings written before the two-size thumbnails have no `thumbnail_sm.jpg` and fall back to serving the full frame; backfill them with `uv run python scripts/shrink_thumbnails.py` (idempotent, `--dry-run` to preview, `--force` to rewrite every copy)

## Tech Stack

- **Backend**: Python ≥3.11 (3.13 on the Pis, via the system interpreter so apt's picamera2 is importable), FastAPI, picamera2, OpenCV (headless), numpy, onnxruntime, httpx, psutil, FFmpeg/arecord on Raspberry Pi
- **Frontend**: React 19, TypeScript 6.0 (pinned: typescript-eslint and editor tsserver need the JS API that the native TypeScript 7 no longer ships), Vite, Tailwind CSS v4, shadcn/ui (Radix base, Vega preset; primitives in `frontend/src/components/ui/`, added with `pnpm dlx shadcn@latest add <name>`), lucide-react icons
- **Tooling**: uv for backend Python env, pnpm for frontend packages, ESLint (typescript-eslint, react-hooks) + Prettier for the frontend
- **Deploy**: systemd on Raspberry Pi, `make deploy` from the laptop (see Deploy), Tailscale for remote access. Pi hardware and network setup for a new node is in `README.md`
