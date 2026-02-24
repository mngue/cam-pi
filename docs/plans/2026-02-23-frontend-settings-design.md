# Frontend Settings Panel — Design

## Problem

All camera behavior is hardcoded. Tuning motion sensitivity, recording duration, or notification preferences requires code changes and a restart.

## Settings

### Motion Detection
| Setting | Type | Range | Default | Description |
|---------|------|-------|---------|-------------|
| `motion_detection_enabled` | bool | — | `true` | Master toggle; when off, never transitions to RECORDING |
| `motion_threshold` | float | 1.0–100.0 | 25.0 | Pixel diff threshold (lower = more sensitive) |
| `motion_min_area` | float | 0.1–10.0 | 0.5 | Min changed area % to trigger |

### Recording
| Setting | Type | Range | Default | Description |
|---------|------|-------|---------|-------------|
| `recording_duration` | int | 5–120 | 30 | Seconds per motion-triggered clip |
| `retention_days` | int | 1–365 | 30 | Auto-delete recordings older than N days |

### Notifications
| Setting | Type | Range | Default | Description |
|---------|------|-------|---------|-------------|
| `notifications_enabled` | bool | — | `true` (if topic set) | Master toggle for ntfy notifications |
| `ntfy_topic` | string | — | from `NTFY_TOPIC` env | ntfy.sh topic name |
| `notification_cooldown` | int | 30–3600 | 300 | Min seconds between notifications |

### Streaming (frontend-only)
| Setting | Type | Range | Default | Description |
|---------|------|-------|---------|-------------|
| `stream_timeout` | int | 30–300 | 60 | Auto-pause live feed after N seconds |

## Architecture

### Backend: `backend/settings.py`

- `Settings` dataclass with all 9 fields, defaults, and validation ranges
- Loads from `backend/settings.json` on startup; falls back to defaults if missing
- `save()` writes current values to JSON
- `update(partial_dict)` validates, applies, and saves
- Singleton pattern matching existing `get_camera()` / `get_state_machine()` style

### Integration with existing modules

- `CameraStateMachine.__init__` reads from `Settings` instance instead of hardcoded defaults
- `MotionDetector.detect()` reads threshold/area from settings (or state machine passes them)
- `_notify()` checks `notifications_enabled` before sending
- Motion check in `_monitor_loop` skips when `motion_detection_enabled` is False
- Settings object is shared; changes apply immediately since the monitor loop reads values each iteration

### API

- `GET /settings` — returns all current settings as JSON
- `PATCH /settings` — accepts partial update, validates ranges, saves to disk, returns updated settings

### Frontend

- Gear icon in header opens a settings modal
- Grouped sections: Motion Detection, Recording, Notifications, Streaming
- Controls: sliders for numeric ranges, toggles for booleans, text input for ntfy topic
- Submit button sends PATCH, closes modal on success
- `stream_timeout` stored in localStorage (frontend-only setting)

## What's NOT included

- Framerate changes (requires camera reconfiguration, risky live)
- Viewer presence timeout (infrastructure-level, not user-facing)
- Resolution changes (requires camera restart)
- Per-camera settings (future work if multi-camera grows)
