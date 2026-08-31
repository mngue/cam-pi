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

Back up the current node settings and optional camera registry:

```bash
make export-config
```

This writes `backend/catcam-config.json`. Pass `--output` directly to
`backend/scripts/export_config.py` when a different destination is needed.
The backup carries only the `settings` and `cameras` blocks, so a leftover
`auth` block from an older install is never copied between machines.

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
