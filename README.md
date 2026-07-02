# Cat Cam

Raspberry Pi security camera with motion-triggered recording, live MJPEG
streaming, and a small React web UI.

## Run

```bash
make install-backend-pi
make run
```

## Development

```bash
make dev
```

Backend tests:

```bash
cd backend
uv run pytest -v
```

Frontend build:

```bash
cd frontend
pnpm run build
```
