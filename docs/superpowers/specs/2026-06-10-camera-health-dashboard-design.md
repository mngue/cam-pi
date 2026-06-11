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

## Frontend API Client

Fold issue #41 into this work by centralizing frontend API calls before adding the health modal.

Add `@tanstack/react-query` and wrap the app in a `QueryClientProvider`. Use React Query for JSON API reads, polling, pagination, cache invalidation, and mutations. Keep media URLs as URL builders because `<img>`, `<video>`, downloads, MJPEG streams, and `sendBeacon` are not normal JSON requests.

Use one shared request layer and a small family of resource-specific hooks rather than one large hook:

- `api/client.ts`: JSON request helper, `ApiError`, query-string helpers, and common response/error handling
- `api/cameraApi.ts`: plain endpoint functions for cameras, status, recordings, detections, settings, snapshots, and manual recording
- `api/mediaUrls.ts`: builders for stream, snapshot, recording video, thumbnail, and detection-frame URLs
- `api/queryKeys.ts`: stable React Query keys that include `baseUrl` and relevant filters
- `hooks/useCameraRegistry.ts`: `/cameras` query and local dev URL patching
- `hooks/useStatus.ts`: `/status` polling, reused by `LiveFeed` and `HealthModal`
- `hooks/useRecordings.ts`: recording list query, pagination/load-more behavior, polling, and delete mutation
- `hooks/useSettings.ts`: settings query and save mutation
- `hooks/useRecordingDetections.ts`: selected-recording detections query

Components should no longer call `fetch()` directly for JSON APIs. They should call resource hooks or plain API functions when React Query is not appropriate. Mutations should invalidate related queries, such as recordings after delete or status after manual recording.

Manual stream control remains special:

- The MJPEG `<img>` uses a centralized stream URL builder.
- `/stream/stop` can use an API helper for button/unmount cleanup.
- `navigator.sendBeacon()` remains direct or wrapped by a tiny helper, because React Query does not own page-unload delivery.

Consistent error behavior should live in `ApiError` and hook return states. This feature will show inline errors only; toast feedback remains future-ready but out of scope.

## Frontend UI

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
- React Query provider is installed and JSON API calls are routed through the shared client/hooks.
- Header button opens and closes the health modal.
- Modal renders populated health data.
- Modal renders fallback states for missing health fields and failed fetches.

## Out of Scope

- A separate `/health` or `/diagnostics` endpoint
- Historical charts or time-series storage
- Exporting logs
- Adding toast notifications
- Changing the live-feed status pill
- Multi-node aggregate health dashboards across all configured cameras
