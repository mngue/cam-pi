# Snapshot Button & Recording Retention Policy

## Snapshot Button

### Backend
- `GET /snapshot` endpoint returns a JPEG frame with `Content-Disposition: attachment` for browser download
- Uses existing `camera.capture_frame()` — starts camera if needed, captures one frame

### Frontend
- Keep existing click-to-pause on the feed with hover pause hint (desktop)
- Add a toolbar below the live feed with two buttons:
  - **Pause/Resume** — same behavior as clicking the feed
  - **Snapshot** — fetches `/snapshot` and triggers file download
- Toolbar is always visible when the feed section is shown, improving mobile usability

## Recording Retention Policy

### Backend
- Add `retention_days=30` parameter to `CameraStateMachine`
- Extend `_free_disk_space()` to also delete recordings (and their thumbnails) older than 30 days
- Uses existing filename timestamp parsing (`%Y-%m-%d_%H-%M-%S`) to determine age
- Runs after every recording completes (existing call site)
