# Pi Monitor Cam

Raspberry Pi security camera ("Cat Cam") with motion-triggered recording. FastAPI backend controls a picamera2 camera through a state machine, React frontend provides live MJPEG viewing and recording playback.

## Setup

After cloning, download the MobileNet-SSD model files (~23 MB) needed for subject detection:

```bash
bash scripts/download_models.sh
```

Then build and run the full app:

```bash
make install-backend-pi
make run
```

Every Pi runs the same backend and serves the built frontend from `frontend/dist`.
Without `backend/cameras.json`, the UI shows the local camera only. Add
`backend/cameras.json` on whichever Pi you want to use as the hub, and that UI
will list the configured cameras.

```bash
cp backend/cameras.json.example backend/cameras.json
```

## Backend development

The backend package lives under `backend/catcam/` and uses `uv` with
`backend/pyproject.toml` for its Python environment.
Install uv first if it is not already available:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then sync and run the backend:

```bash
cd backend
uv sync --dev
uv run pytest -v
uv run uvicorn catcam.app:app --host 0.0.0.0 --port 8000
```

On the Raspberry Pi, use the Makefile target that creates a uv venv with
access to apt-installed camera bindings:

```bash
make install-backend-pi
```

## Frontend development

The frontend uses pnpm:

```bash
cd frontend
pnpm install
pnpm run dev
pnpm run build
```

For local HMR development, run both dev servers:

```bash
make dev
```
