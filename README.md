# Pi Monitor Cam

Raspberry Pi security camera ("Cat Cam") with motion-triggered recording. FastAPI backend controls a picamera2 camera through a state machine, React frontend provides live MJPEG viewing and recording playback.

## Setup

After cloning, download the MobileNet-SSD model files (~23 MB) needed for subject detection:

```bash
bash scripts/download_models.sh
```

Then build and run normally:

```bash
make install-backend-pi
bash scripts/run.sh
```

## Backend development

The backend uses `uv` and `backend/pyproject.toml` for its Python environment.
Install uv first if it is not already available:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then sync and run the backend:

```bash
cd backend
uv sync --dev
uv run pytest -v
uv run uvicorn main:app --host 0.0.0.0 --port 8000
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
