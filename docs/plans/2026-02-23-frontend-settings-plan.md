# Frontend Settings Panel — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add a settings panel to the frontend that lets users configure motion detection, recording, notifications, and streaming behavior — persisted to disk and applied live.

**Architecture:** New `backend/settings.py` module with a `Settings` dataclass, JSON file persistence, and GET/PATCH API endpoints. Frontend gets a new `SettingsModal` component opened via gear icon in header. The state machine reads settings dynamically each loop iteration so changes apply immediately.

**Tech Stack:** Python dataclasses + JSON, FastAPI endpoints, React state + fetch

---

### Task 1: Backend Settings Module

**Files:**
- Create: `backend/settings.py`

**Step 1: Create settings module with dataclass, validation, load/save**

```python
import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

SETTINGS_FILE = Path(__file__).parent / "settings.json"

# Validation ranges: (min, max) or None for no range
RANGES = {
    "motion_threshold": (1.0, 100.0),
    "motion_min_area": (0.1, 10.0),
    "recording_duration": (5, 120),
    "retention_days": (1, 365),
    "notification_cooldown": (30, 3600),
}


@dataclass
class Settings:
    motion_detection_enabled: bool = True
    motion_threshold: float = 25.0
    motion_min_area: float = 0.5
    recording_duration: int = 30
    retention_days: int = 30
    notifications_enabled: bool = True
    ntfy_topic: str = ""
    notification_cooldown: int = 300

    def __post_init__(self):
        # Env var as initial default for ntfy_topic if not set from file
        if not self.ntfy_topic:
            self.ntfy_topic = os.environ.get("NTFY_TOPIC", "")

    def save(self):
        SETTINGS_FILE.write_text(json.dumps(asdict(self), indent=2) + "\n")
        logger.info("Settings saved to %s", SETTINGS_FILE)

    def update(self, data: dict) -> dict[str, str]:
        """Validate and apply partial update. Returns dict of errors (empty = success)."""
        errors: dict[str, str] = {}
        for key, value in data.items():
            if not hasattr(self, key):
                errors[key] = "unknown setting"
                continue
            if key in RANGES:
                lo, hi = RANGES[key]
                if not (lo <= value <= hi):
                    errors[key] = f"must be between {lo} and {hi}"
                    continue
            setattr(self, key, value)
        if not errors:
            self.save()
        return errors

    def to_dict(self) -> dict:
        return asdict(self)


def _load_settings() -> Settings:
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text())
            # Filter to known fields only
            known = {k for k in Settings.__dataclass_fields__}
            filtered = {k: v for k, v in data.items() if k in known}
            return Settings(**filtered)
        except (json.JSONDecodeError, TypeError) as e:
            logger.warning("Failed to load settings, using defaults: %s", e)
    return Settings()


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = _load_settings()
    return _settings
```

**Step 2: Verify module imports cleanly**

Run: `cd /home/michael/dev/pi-monitor-cam/backend && python -c "from settings import get_settings; s = get_settings(); print(s.to_dict())"`
Expected: prints dict with all defaults

**Step 3: Commit**

```bash
git add backend/settings.py
git commit -m "feat: add settings module with JSON persistence"
```

---

### Task 2: Wire Settings Into State Machine

**Files:**
- Modify: `backend/state.py`
- Modify: `backend/motion.py`

**Step 1: Update CameraStateMachine to read from Settings**

In `backend/state.py`, change `__init__` to accept a settings object and read values from it each loop iteration instead of using instance variables:

```python
# At top of file, add:
from settings import get_settings

# In __init__, replace the parameter defaults:
def __init__(self, recordings_dir: str = "recordings"):
    self.recordings_dir = Path(recordings_dir)
    self.recordings_dir.mkdir(exist_ok=True)

    self._state = CameraState.MONITORING
    self._viewer_count = 0
    self._last_viewer_time = 0.0
    self._last_viewer_heartbeat = 0.0
    self._lock = threading.Lock()
    self._motion_detector = MotionDetector()
    self._monitor_thread: threading.Thread | None = None
    self._running = False
    self._last_notification_time = 0.0
```

In `_monitor_loop`, read settings each iteration:
- Replace `self.presence_timeout` → `get_settings().presence_timeout` ... wait, presence_timeout isn't in settings. Keep it hardcoded at 5.0.
- Actually, keep `presence_timeout` and `streaming_timeout` as hardcoded instance vars (not user-facing).
- Replace `self.recording_duration` → `get_settings().recording_duration`
- Replace `self.retention_days` → `get_settings().retention_days`
- Replace `self.ntfy_topic` → `get_settings().ntfy_topic`
- Replace `self._notification_cooldown` → `get_settings().notification_cooldown`
- Add motion_detection_enabled check before `self._motion_detector.detect()`
- Add notifications_enabled check in `_notify()`

Specific changes in `_monitor_loop`:
```python
# In the MONITORING branch, before calling detect:
settings = get_settings()
if not settings.motion_detection_enabled:
    time.sleep(2)
    continue

if self._motion_detector.detect(frame_a, frame_b, settings.motion_threshold, settings.motion_min_area):
```

In `_notify`:
```python
def _notify(self, message: str):
    settings = get_settings()
    if not settings.notifications_enabled or not settings.ntfy_topic:
        return
    now = time.time()
    if now - self._last_notification_time < settings.notification_cooldown:
        logger.debug("Notification suppressed (cooldown): %s", message)
        return
    self._last_notification_time = now
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{settings.ntfy_topic}",
            data=message.encode(),
            headers={"Title": "Cat Cam"},
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception as e:
        logger.warning("Failed to send notification: %s", e)
```

In `_record`:
```python
camera.record_video(str(filepath), get_settings().recording_duration)
```

In `_free_disk_space`:
```python
# Replace self.retention_days with get_settings().retention_days
settings = get_settings()
if settings.retention_days > 0:
    ...
    if (now - dt).days > settings.retention_days:
```

**Step 2: Update MotionDetector.detect to accept threshold/area params**

In `backend/motion.py`, change `detect` signature to accept optional overrides:

```python
def detect(self, frame_a: bytes, frame_b: bytes,
           threshold: float | None = None,
           min_area_percent: float | None = None) -> bool:
    thresh_val = threshold if threshold is not None else self.threshold
    area_val = min_area_percent if min_area_percent is not None else self.min_area_percent
    # ... use thresh_val and area_val instead of self.threshold / self.min_area_percent
```

**Step 3: Update get_state_machine to use simplified constructor**

```python
def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
```

**Step 4: Verify backend starts**

Run: `cd /home/michael/dev/pi-monitor-cam/backend && python -c "from state import CameraStateMachine; print('OK')"`
Expected: `OK`

**Step 5: Commit**

```bash
git add backend/state.py backend/motion.py
git commit -m "feat: wire settings into state machine and motion detector"
```

---

### Task 3: API Endpoints

**Files:**
- Modify: `backend/main.py`

**Step 1: Add GET and PATCH /settings endpoints**

```python
# Add import at top:
from settings import get_settings

# Add endpoints (before the frontend static file mount):

@app.get("/settings")
def read_settings():
    return get_settings().to_dict()


@app.patch("/settings")
def update_settings(data: dict):
    errors = get_settings().update(data)
    if errors:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=422, content={"errors": errors})
    return get_settings().to_dict()
```

**Step 2: Add /settings to Vite dev proxy**

In `frontend/vite.config.ts`, add `/settings` to the proxy list.

**Step 3: Commit**

```bash
git add backend/main.py frontend/vite.config.ts
git commit -m "feat: add GET/PATCH /settings API endpoints"
```

---

### Task 4: Frontend Settings Modal

**Files:**
- Create: `frontend/src/components/SettingsModal.tsx`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/index.css`

**Step 1: Create SettingsModal component**

`frontend/src/components/SettingsModal.tsx`:

```tsx
import { useEffect, useState } from "react";

interface BackendSettings {
  motion_detection_enabled: boolean;
  motion_threshold: number;
  motion_min_area: number;
  recording_duration: number;
  retention_days: number;
  notifications_enabled: boolean;
  ntfy_topic: string;
  notification_cooldown: number;
}

interface Props {
  baseUrl?: string;
  onClose: () => void;
  streamTimeout: number;
  onStreamTimeoutChange: (val: number) => void;
}

function SettingsModal({ baseUrl = "", onClose, streamTimeout, onStreamTimeoutChange }: Props) {
  const [settings, setSettings] = useState<BackendSettings | null>(null);
  const [localStreamTimeout, setLocalStreamTimeout] = useState(streamTimeout);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch(`${baseUrl}/settings`)
      .then((r) => r.json())
      .then(setSettings)
      .catch(() => setError("Failed to load settings"));
  }, [baseUrl]);

  const handleSave = async () => {
    if (!settings) return;
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}/settings`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(settings),
      });
      if (!res.ok) {
        const data = await res.json();
        setError(Object.values(data.errors || {}).join(", "));
        return;
      }
      onStreamTimeoutChange(localStreamTimeout);
      onClose();
    } catch {
      setError("Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  if (!settings) return null;

  const update = <K extends keyof BackendSettings>(key: K, val: BackendSettings[K]) =>
    setSettings((s) => (s ? { ...s, [key]: val } : s));

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal settings-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Settings</h3>
          <button onClick={onClose}>✕</button>
        </div>
        <div className="settings-body">
          <section className="settings-section">
            <h4>Motion Detection</h4>
            <label className="settings-toggle">
              <span>Enabled</span>
              <input type="checkbox" checked={settings.motion_detection_enabled}
                onChange={(e) => update("motion_detection_enabled", e.target.checked)} />
            </label>
            <label className="settings-range">
              <span>Sensitivity threshold ({settings.motion_threshold})</span>
              <input type="range" min="1" max="100" step="0.5"
                value={settings.motion_threshold}
                onChange={(e) => update("motion_threshold", parseFloat(e.target.value))} />
            </label>
            <label className="settings-range">
              <span>Min area % ({settings.motion_min_area})</span>
              <input type="range" min="0.1" max="10" step="0.1"
                value={settings.motion_min_area}
                onChange={(e) => update("motion_min_area", parseFloat(e.target.value))} />
            </label>
          </section>

          <section className="settings-section">
            <h4>Recording</h4>
            <label className="settings-range">
              <span>Duration ({settings.recording_duration}s)</span>
              <input type="range" min="5" max="120" step="5"
                value={settings.recording_duration}
                onChange={(e) => update("recording_duration", parseInt(e.target.value))} />
            </label>
            <label className="settings-range">
              <span>Retention ({settings.retention_days} days)</span>
              <input type="range" min="1" max="365" step="1"
                value={settings.retention_days}
                onChange={(e) => update("retention_days", parseInt(e.target.value))} />
            </label>
          </section>

          <section className="settings-section">
            <h4>Notifications</h4>
            <label className="settings-toggle">
              <span>Enabled</span>
              <input type="checkbox" checked={settings.notifications_enabled}
                onChange={(e) => update("notifications_enabled", e.target.checked)} />
            </label>
            <label className="settings-input">
              <span>ntfy topic</span>
              <input type="text" value={settings.ntfy_topic}
                onChange={(e) => update("ntfy_topic", e.target.value)}
                placeholder="my-catcam-topic" />
            </label>
            <label className="settings-range">
              <span>Cooldown ({settings.notification_cooldown}s)</span>
              <input type="range" min="30" max="3600" step="30"
                value={settings.notification_cooldown}
                onChange={(e) => update("notification_cooldown", parseInt(e.target.value))} />
            </label>
          </section>

          <section className="settings-section">
            <h4>Streaming</h4>
            <label className="settings-range">
              <span>Auto-pause timeout ({localStreamTimeout}s)</span>
              <input type="range" min="30" max="300" step="10"
                value={localStreamTimeout}
                onChange={(e) => setLocalStreamTimeout(parseInt(e.target.value))} />
            </label>
          </section>

          {error && <div className="settings-error">{error}</div>}

          <div className="settings-actions">
            <button className="settings-cancel" onClick={onClose}>Cancel</button>
            <button className="settings-save" onClick={handleSave} disabled={saving}>
              {saving ? "Saving..." : "Save"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export default SettingsModal;
```

**Step 2: Add gear icon to App.tsx header and wire up modal**

In `frontend/src/App.tsx`:
- Add `import SettingsModal`
- Add `showSettings` state
- Add `streamTimeout` state backed by localStorage
- Pass `streamTimeout` to `LiveFeed` as prop
- Add gear button in header
- Render `SettingsModal` when open

**Step 3: Update LiveFeed to accept streamTimeout prop**

In `frontend/src/components/LiveFeed.tsx`:
- Add `streamTimeout` to `LiveFeedProps`
- Replace hardcoded `STREAM_TIMEOUT_MS = 60_000` with `(props.streamTimeout ?? 60) * 1000`

**Step 4: Add settings CSS to index.css**

```css
/* Settings Modal */
.settings-modal {
  width: 100%;
  max-width: 480px;
}

.settings-body {
  padding: 1rem;
  max-height: 70vh;
  overflow-y: auto;
}

.settings-section {
  margin-bottom: 1.5rem;
}

.settings-section h4 {
  font-size: 0.9rem;
  color: #888;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  margin-bottom: 0.75rem;
}

.settings-toggle,
.settings-range,
.settings-input {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0.5rem 0;
  font-size: 0.9rem;
}

.settings-range {
  flex-direction: column;
  align-items: stretch;
  gap: 0.25rem;
}

.settings-range span {
  display: flex;
  justify-content: space-between;
}

.settings-range input[type="range"] {
  width: 100%;
  accent-color: #22c55e;
}

.settings-input input[type="text"] {
  background: #2a2a2a;
  border: 1px solid #444;
  border-radius: 4px;
  color: #fff;
  padding: 0.4rem 0.5rem;
  font-size: 0.85rem;
  width: 180px;
}

.settings-toggle input[type="checkbox"] {
  width: 18px;
  height: 18px;
  accent-color: #22c55e;
}

.settings-error {
  color: #ef4444;
  font-size: 0.85rem;
  padding: 0.5rem 0;
}

.settings-actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.5rem;
  padding-top: 1rem;
  border-top: 1px solid #333;
}

.settings-cancel,
.settings-save {
  padding: 0.5rem 1rem;
  border-radius: 6px;
  font-size: 0.9rem;
  cursor: pointer;
}

.settings-cancel {
  background: #333;
  border: 1px solid #444;
  color: #fff;
}

.settings-save {
  background: #22c55e;
  border: none;
  color: #000;
  font-weight: 500;
}

.settings-save:disabled {
  opacity: 0.5;
}

.settings-gear {
  background: none;
  border: none;
  color: #888;
  font-size: 1.25rem;
  cursor: pointer;
  padding: 0.25rem;
  transition: color 0.2s;
}

.settings-gear:hover {
  color: #fff;
}
```

**Step 5: Commit**

```bash
git add frontend/src/components/SettingsModal.tsx frontend/src/App.tsx frontend/src/components/LiveFeed.tsx frontend/src/index.css
git commit -m "feat: add settings modal with full UI controls"
```

---

### Task 5: Add settings.json to .gitignore

**Files:**
- Modify: `.gitignore` (or create if missing)

**Step 1: Add settings.json to gitignore**

Add `backend/settings.json` to `.gitignore` so per-device settings aren't committed.

**Step 2: Commit**

```bash
git add .gitignore
git commit -m "chore: gitignore backend/settings.json"
```

---

### Task 6: Manual Integration Test

**Step 1: Start backend and frontend dev server**

Run: `cd /home/michael/dev/pi-monitor-cam && SKIP_BUILD=1 ./run.sh` (in one terminal)
Run: `cd /home/michael/dev/pi-monitor-cam/frontend && npm run dev` (in another)

**Step 2: Verify settings flow**

1. Open frontend, click gear icon — modal should open with defaults
2. Change motion threshold to 50, click Save
3. Verify `backend/settings.json` was created with new value
4. Refresh page, reopen settings — value should persist at 50
5. Disable motion detection toggle, save — monitor loop should skip motion checks (check logs)

**Step 3: Final commit if any fixes needed**
