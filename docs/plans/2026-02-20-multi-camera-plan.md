# Multi-Camera Support Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add multi-camera support so one hub Pi serves a unified frontend that talks directly to multiple camera nodes over Tailscale.

**Architecture:** Frontend-direct approach. Each Pi runs the same backend. The hub Pi reads a `cameras.json` config and exposes `GET /cameras`. The frontend fetches the camera list and talks to each node directly using its Tailscale URL. No proxying.

**Tech Stack:** Python/FastAPI (backend), React/TypeScript/Vite (frontend)

**Design doc:** `docs/plans/2026-02-20-multi-camera-design.md`

---

### Task 1: Backend — `GET /cameras` endpoint

**Files:**
- Create: `backend/cameras.json.example`
- Modify: `backend/main.py:1-15` (imports), `backend/main.py:87-94` (near `/status`)

**Step 1: Create example config file**

Create `backend/cameras.json.example`:
```json
[
  {"id": "pi-hub", "name": "pi-hub", "url": ""},
  {"id": "pi-catcam", "name": "pi-catcam", "url": "http://pi-catcam:8000"}
]
```

**Step 2: Add `/cameras` endpoint to `main.py`**

Add import at top of `main.py`:
```python
import json
import socket
```

Add endpoint after the `/status` endpoint (after line ~94):
```python
CAMERAS_FILE = Path(__file__).parent / "cameras.json"


@app.get("/cameras")
def list_cameras():
    if CAMERAS_FILE.exists():
        return json.loads(CAMERAS_FILE.read_text())
    hostname = socket.gethostname()
    return [{"id": hostname, "name": hostname, "url": ""}]
```

**Step 3: Add `/cameras` to Vite dev proxy**

Add to the proxy config in `frontend/vite.config.ts`:
```typescript
"/cameras": "http://localhost:8000",
```

**Step 4: Verify manually**

Run: `cd backend && python -c "import main; print('imports ok')"`
Expected: No import errors.

**Step 5: Commit**

```bash
git add backend/cameras.json.example backend/main.py frontend/vite.config.ts
git commit -m "feat: add /cameras endpoint for multi-camera registry"
```

---

### Task 2: Frontend — Camera type and context

**Files:**
- Create: `frontend/src/types.ts`

**Step 1: Create shared types file**

Create `frontend/src/types.ts`:
```typescript
export interface Camera {
  id: string;
  name: string;
  url: string;
}

export interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
  has_thumbnail: boolean;
  camera_id?: string;
  camera_name?: string;
}
```

**Step 2: Commit**

```bash
git add frontend/src/types.ts
git commit -m "feat: add shared Camera and Recording types"
```

---

### Task 3: Frontend — Add `baseUrl` prop to LiveFeed

**Files:**
- Modify: `frontend/src/components/LiveFeed.tsx`

This task parameterizes all fetch calls and URLs in LiveFeed to use a `baseUrl` prop. When `baseUrl` is `""`, behavior is identical to today (relative URLs).

**Step 1: Update LiveFeedProps and all URLs**

In `frontend/src/components/LiveFeed.tsx`:

1. Add `baseUrl` to the props interface:
```typescript
interface LiveFeedProps {
  active?: boolean;
  baseUrl?: string;
}
```

2. Destructure it in the component:
```typescript
function LiveFeed({ active = true, baseUrl = "" }: LiveFeedProps) {
```

3. Replace all hardcoded URL paths — every `fetch(` and `src=` must be prefixed with `baseUrl`:
   - `fetch("/stream/stop"` → `fetch(\`${baseUrl}/stream/stop\``
   - `fetch("/status"` → `fetch(\`${baseUrl}/status\``
   - `fetch("/snapshot"` → `fetch(\`${baseUrl}/snapshot\``
   - `navigator.sendBeacon("/stream/stop"` → `navigator.sendBeacon(\`${baseUrl}/stream/stop\``
   - `src={\`/stream?t=${streamKey}\`}` → `src={\`${baseUrl}/stream?t=${streamKey}\`}`

**Step 2: Verify no hardcoded paths remain**

Search the file for any remaining `"/` paths that should use baseUrl.

**Step 3: Commit**

```bash
git add frontend/src/components/LiveFeed.tsx
git commit -m "feat: parameterize LiveFeed URLs with baseUrl prop"
```

---

### Task 4: Frontend — Add `baseUrl` prop to RecordingList

**Files:**
- Modify: `frontend/src/components/RecordingList.tsx`

**Step 1: Update Props and all URLs**

In `frontend/src/components/RecordingList.tsx`:

1. Add `baseUrl` to the Props interface:
```typescript
interface Props {
  onSelect: (recording: Recording) => void;
  baseUrl?: string;
}
```

2. Destructure it:
```typescript
function RecordingList({ onSelect, baseUrl = "" }: Props) {
```

3. Replace all hardcoded URL paths:
   - `fetch("/recordings"` → `fetch(\`${baseUrl}/recordings\`` (appears twice: fetchRecordings and deleteSelected)
   - `src={\`/recordings/${rec.id}/thumbnail\`}` → `src={\`${baseUrl}/recordings/${rec.id}/thumbnail\`}`

**Step 2: Verify no hardcoded paths remain**

Search the file for any remaining `"/` paths.

**Step 3: Commit**

```bash
git add frontend/src/components/RecordingList.tsx
git commit -m "feat: parameterize RecordingList URLs with baseUrl prop"
```

---

### Task 5: Frontend — Camera selector in App.tsx

**Files:**
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/index.css`

This is the main integration task. App fetches the camera list from `/cameras`, renders tabs, and passes the selected camera's `url` as `baseUrl` to LiveFeed and RecordingList.

**Step 1: Rewrite App.tsx**

Replace `frontend/src/App.tsx` with:

```typescript
import { useEffect, useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";
import { Camera, Recording } from "./types";

function App() {
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [activeCamera, setActiveCamera] = useState<Camera | null>(null);
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(null);

  useEffect(() => {
    fetch("/cameras")
      .then((res) => res.json())
      .then((data: Camera[]) => {
        setCameras(data);
        if (data.length > 0) setActiveCamera(data[0]);
      })
      .catch(() => {
        // Fallback: single local camera (backward compat)
        const fallback = { id: "local", name: "Camera", url: "" };
        setCameras([fallback]);
        setActiveCamera(fallback);
      });
  }, []);

  const handleSelectRecording = (rec: Recording) => {
    // Attach camera context so the modal knows the base URL for video playback
    setSelectedRecording({ ...rec, camera_id: activeCamera?.id });
  };

  const baseUrl = activeCamera?.url ?? "";

  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
        {cameras.length > 1 && (
          <nav className="camera-tabs">
            {cameras.map((cam) => (
              <button
                key={cam.id}
                className={`camera-tab ${activeCamera?.id === cam.id ? "active" : ""}`}
                onClick={() => {
                  setActiveCamera(cam);
                  setSelectedRecording(null);
                }}
              >
                {cam.name}
              </button>
            ))}
          </nav>
        )}
      </header>
      <main>
        {activeCamera && (
          <>
            <LiveFeed
              key={activeCamera.id}
              active={!selectedRecording}
              baseUrl={baseUrl}
            />
            <RecordingList
              key={`rec-${activeCamera.id}`}
              onSelect={handleSelectRecording}
              baseUrl={baseUrl}
            />
          </>
        )}
        {selectedRecording && (
          <div className="modal-overlay" onClick={() => setSelectedRecording(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-header">
                <h3>{selectedRecording.timestamp}</h3>
                <button onClick={() => setSelectedRecording(null)}>✕</button>
              </div>
              <video
                src={`${baseUrl}/recordings/${selectedRecording.id}`}
                controls
                autoPlay
                className="modal-video"
              />
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default App;
```

Key changes:
- Fetches `/cameras` on mount, falls back to single local camera
- Camera tabs in header (only shown when >1 camera)
- `key={activeCamera.id}` on LiveFeed/RecordingList forces remount on camera switch (clean state reset)
- Video modal uses `baseUrl` for the recording URL

**Step 2: Add camera tab styles to `index.css`**

Add after the `header h1` rule (~line 32):

```css
.camera-tabs {
  display: flex;
  gap: 0.5rem;
}

.camera-tab {
  padding: 0.4rem 0.75rem;
  font-size: 0.875rem;
  color: #888;
  background: #2a2a2a;
  border: 1px solid #333;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.2s, border-color 0.2s;
}

.camera-tab:hover {
  color: #fff;
  border-color: #555;
}

.camera-tab.active {
  color: #fff;
  border-color: #22c55e;
  background: #1a3a1a;
}
```

**Step 3: Commit**

```bash
git add frontend/src/App.tsx frontend/src/index.css
git commit -m "feat: add camera selector tabs and multi-camera UI"
```

---

### Task 6: Update Recording type in RecordingList

**Files:**
- Modify: `frontend/src/components/RecordingList.tsx`

**Step 1: Use shared Recording type**

In `RecordingList.tsx`, remove the local `Recording` interface and import from types:

```typescript
import { Recording } from "../types";
```

Update the `Props` interface — `onSelect` already uses `Recording`, so this is just switching the import.

**Step 2: Commit**

```bash
git add frontend/src/components/RecordingList.tsx
git commit -m "refactor: use shared Recording type in RecordingList"
```

---

### Task 7: Add `.gitignore` entry and documentation

**Files:**
- Modify: `.gitignore`
- Modify: `CLAUDE.md`

**Step 1: Add cameras.json to `.gitignore`**

Add to `.gitignore`:
```
backend/cameras.json
```

This keeps the actual config (with real hostnames) out of git while the `.example` file stays tracked.

**Step 2: Update CLAUDE.md**

Add to the API endpoints table:
```
| `/cameras` | GET | List configured camera nodes |
```

Add a "Multi-Camera" section under Key Configuration:
```
- Camera registry: `backend/cameras.json` (optional, single-camera fallback)
```

**Step 3: Commit**

```bash
git add .gitignore CLAUDE.md
git commit -m "docs: update docs and gitignore for multi-camera support"
```

---

### Task 8: Manual integration test

**Steps:**

1. Build frontend: `cd frontend && npm run build`
2. Start backend: `cd backend && uvicorn main:app --host 0.0.0.0 --port 8000`
3. Verify single-camera mode works (no `cameras.json`): open browser, confirm live feed and recordings work as before
4. Create `backend/cameras.json` with the hub entry only, verify tabs don't show (single camera)
5. Add a second entry to `cameras.json` pointing to any reachable host (or a fake one), verify tabs appear
6. If the second Pi is available on Tailscale, verify its stream loads when selected

---

## Summary

| Task | Description | Files |
|------|-------------|-------|
| 1 | Backend `/cameras` endpoint | `main.py`, `cameras.json.example`, `vite.config.ts` |
| 2 | Shared TypeScript types | `types.ts` |
| 3 | Parameterize LiveFeed URLs | `LiveFeed.tsx` |
| 4 | Parameterize RecordingList URLs | `RecordingList.tsx` |
| 5 | Camera selector in App | `App.tsx`, `index.css` |
| 6 | Use shared Recording type | `RecordingList.tsx` |
| 7 | Gitignore + docs | `.gitignore`, `CLAUDE.md` |
| 8 | Manual integration test | — |
