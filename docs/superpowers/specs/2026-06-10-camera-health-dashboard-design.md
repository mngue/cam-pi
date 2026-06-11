# Camera Health Dashboard Design

**Date:** 2026-06-10
**Status:** Approved

## Goal

Expose camera and system health from the existing status flow, then show it behind a header `Stats` button. The main page should remain focused on the live camera and recordings. Health details appear only when the user opens the modal.

## User Experience

Add a compact header action labeled `Stats` near the existing settings control. Clicking it opens a centered modal titled `Camera Health`.

The modal leads with four system cards:

- Memory
- CPU
- CPU temperature
- Disk available

Secondary sections show camera-specific diagnostics:

- Current camera mode
- Viewer count
- Audio availability
- Backend uptime
- Last recording time
- Recent warnings/errors

The modal fetches fresh health data when opened and polls while open. Closing the modal stops the polling. The existing live-feed mode pill remains in place for at-a-glance status outside the modal.

## API Shape

Keep `GET /status` backward-compatible by preserving the existing top-level fields:

```json
{
  "mode": "monitoring",
  "viewer_count": 0,
  "recording_count": 42
}
```

Add a nested `health` object:

```json
{
  "mode": "monitoring",
  "viewer_count": 0,
  "recording_count": 42,
  "health": {
    "cpu_percent": 18.2,
    "memory_percent": 41.0,
    "process_memory_mb": 326.4,
    "cpu_temp_c": 58.0,
    "disk_free_gb": 42.3,
    "disk_total_gb": 128.0,
    "backend_uptime_seconds": 18320,
    "audio_available": true,
    "last_recording_time": "2026-06-10 08:14:00",
    "recent_errors": [
      {
        "level": "WARNING",
        "message": "Audio pre-roll buffer failed to start",
        "timestamp": "2026-06-10T08:10:14"
      }
    ]
  }
}
```

If a value cannot be read on the current platform, return `null` for that field rather than failing the whole status request. For example, `cpu_temp_c` may be `null` on development machines that do not expose Pi thermal sensors.

## Backend

Add a small health snapshot helper in or near `backend/state.py`. It should gather:

- System CPU percent via `psutil`
- System memory percent via `psutil.virtual_memory()`
- Backend process memory via `psutil.Process().memory_info()`
- CPU temperature via `psutil.sensors_temperatures()`
- Disk usage for `recordings_dir` via `shutil.disk_usage()`
- Backend uptime from the state machine creation time
- Audio availability via the existing ALSA device check path in `camera.py`
- Last recording time from the indexed recordings list
- Recent errors from an in-memory logging buffer

Add a capped logging handler during app startup or module initialization that stores recent `WARNING` and `ERROR` records from the app. Keep only a small number, such as 5, so status remains lightweight and safe to poll. The buffer should store timestamp, level, logger name if useful, and formatted message.

Do not change recording behavior, camera state transitions, audio capture, or retention behavior as part of this feature.

## Frontend

Add a typed `HealthModal` component and extend the shared frontend status type.

The modal layout:

- Header: title `Camera Health`, updated timestamp, close button
- Primary stat grid: Memory, CPU, Temp, Disk Avail
- Camera section: mode, viewers, audio, uptime, last recording
- Recent errors section: empty state when no recent warnings/errors exist

Place the `Stats` button in the app header next to settings. Opening the modal should not stop the live stream. The modal should use responsive grid rules so the four stat cards collapse cleanly on mobile.

## Error Handling

- If `/status` fails while the modal is open, show a concise connection error inside the modal.
- If health fields are missing because the frontend is talking to an older camera node, show `Unknown`/`Unavailable` for those fields and keep the modal usable.
- Recent errors are diagnostic only. They should not block or change any camera operation.

## Testing

Backend tests should verify:

- `/status` still returns `mode`, `viewer_count`, and `recording_count`.
- `/status` includes a `health` object with the expected keys.
- Temperature fallback returns `null` when no sensor is exposed.
- Recent warning/error records appear in the health payload and are capped.

Frontend verification should include:

- TypeScript/build passes.
- Header button opens and closes the health modal.
- Modal renders populated health data.
- Modal renders fallback states for missing health fields and failed fetches.

## Out of Scope

- A separate `/health` or `/diagnostics` endpoint
- Historical charts or time-series storage
- Exporting logs
- Changing the live-feed status pill
- Multi-node aggregate health dashboards across all configured cameras
