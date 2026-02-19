# Cat Cam Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a web-based security camera with live MJPEG streaming and motion-triggered recording for cat monitoring.

**Architecture:** FastAPI backend controls picamera2, serves MJPEG stream, detects motion, and saves MP4 recordings. React frontend displays live feed and recording playback. State machine switches between streaming (viewer present) and monitoring (no viewers).

**Tech Stack:** Python 3.13, FastAPI, picamera2, OpenCV (motion detection), React 18, TypeScript, Vite

---

## Task 1: Backend Project Setup

**Files:**
- Create: `backend/requirements.txt`
- Create: `backend/main.py`
- Create: `recordings/.gitkeep`
- Create: `.gitignore`

**Step 1: Create requirements.txt**

```txt
fastapi==0.115.0
uvicorn[standard]==0.30.0
picamera2==0.3.33
opencv-python-headless==4.9.0.80
numpy==1.26.4
```

**Step 2: Create minimal FastAPI app**

```python
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Cat Cam")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/status")
def get_status():
    return {"mode": "starting", "recording_count": 0}
```

**Step 3: Create .gitignore**

```
recordings/*.mp4
__pycache__/
*.pyc
.venv/
node_modules/
dist/
.env
```

**Step 4: Create recordings directory**

```bash
mkdir -p recordings && touch recordings/.gitkeep
```

**Step 5: Install dependencies and verify server starts**

Run: `cd backend && pip install -r requirements.txt`
Run: `cd backend && timeout 5 uvicorn main:app --host 0.0.0.0 --port 8000 || true`
Expected: Server starts, "Uvicorn running on http://0.0.0.0:8000"

**Step 6: Commit**

```bash
git add -A && git commit -m "feat: initialize backend with FastAPI"
```

---

## Task 2: Camera Module

**Files:**
- Create: `backend/camera.py`

**Step 1: Create camera wrapper module**

```python
import io
import threading
import time
from typing import Callable, Generator

from picamera2 import Picamera2
from picamera2.encoders import H264Encoder, JpegEncoder, Quality
from picamera2.outputs import FileOutput, CircularOutput


class Camera:
    def __init__(self, resolution: tuple[int, int] = (1280, 720), framerate: int = 20):
        self.resolution = resolution
        self.framerate = framerate
        self.picam2 = Picamera2()
        self._lock = threading.Lock()
        self._frame: bytes | None = None
        self._running = False
        self._configure()

    def _configure(self):
        config = self.picam2.create_video_configuration(
            main={"size": self.resolution, "format": "RGB888"},
            controls={"FrameRate": self.framerate},
        )
        self.picam2.configure(config)

    def start(self):
        with self._lock:
            if not self._running:
                self.picam2.start()
                self._running = True

    def stop(self):
        with self._lock:
            if self._running:
                self.picam2.stop()
                self._running = False

    def capture_frame(self) -> bytes:
        """Capture a single JPEG frame."""
        buffer = io.BytesIO()
        self.picam2.capture_file(buffer, format="jpeg")
        return buffer.getvalue()

    def stream_frames(self) -> Generator[bytes, None, None]:
        """Generate JPEG frames continuously."""
        interval = 1.0 / self.framerate
        while self._running:
            start = time.time()
            yield self.capture_frame()
            elapsed = time.time() - start
            if elapsed < interval:
                time.sleep(interval - elapsed)

    def record_video(self, filepath: str, duration: float = 30.0):
        """Record H264 video to file."""
        encoder = H264Encoder()
        self.picam2.start_encoder(encoder, FileOutput(filepath))
        time.sleep(duration)
        self.picam2.stop_encoder()


# Singleton instance
_camera: Camera | None = None


def get_camera() -> Camera:
    global _camera
    if _camera is None:
        _camera = Camera()
        _camera.start()
    return _camera
```

**Step 2: Verify module imports**

Run: `cd backend && python -c "from camera import Camera; print('OK')"`
Expected: "OK"

**Step 3: Commit**

```bash
git add backend/camera.py && git commit -m "feat: add picamera2 wrapper module"
```

---

## Task 3: MJPEG Streaming Endpoint

**Files:**
- Modify: `backend/main.py`

**Step 1: Add streaming endpoint to main.py**

```python
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from camera import get_camera

app = FastAPI(title="Cat Cam")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Track active stream viewers
_viewer_count = 0
_viewer_lock = __import__("threading").Lock()


def _generate_mjpeg():
    global _viewer_count
    with _viewer_lock:
        _viewer_count += 1

    try:
        camera = get_camera()
        for frame in camera.stream_frames():
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
    finally:
        with _viewer_lock:
            _viewer_count -= 1


@app.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/status")
def get_status():
    return {
        "mode": "streaming" if _viewer_count > 0 else "monitoring",
        "viewer_count": _viewer_count,
        "recording_count": 0,
    }
```

**Step 2: Test streaming endpoint starts**

Run: `cd backend && timeout 3 uvicorn main:app --host 0.0.0.0 --port 8000 &; sleep 2; curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/status; pkill -f uvicorn || true`
Expected: "200"

**Step 3: Commit**

```bash
git add backend/main.py && git commit -m "feat: add MJPEG streaming endpoint"
```

---

## Task 4: Motion Detection Module

**Files:**
- Create: `backend/motion.py`

**Step 1: Create motion detection module**

```python
import cv2
import numpy as np


class MotionDetector:
    def __init__(self, threshold: float = 25.0, min_area_percent: float = 0.5):
        """
        Args:
            threshold: Pixel difference threshold (0-255)
            min_area_percent: Minimum changed area as percent of frame
        """
        self.threshold = threshold
        self.min_area_percent = min_area_percent
        self._prev_gray: np.ndarray | None = None

    def detect(self, frame: bytes) -> bool:
        """Check if motion is detected in frame.

        Args:
            frame: JPEG image bytes

        Returns:
            True if motion detected
        """
        # Decode JPEG to numpy array
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        # Convert to grayscale and blur
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (21, 21), 0)

        # First frame - no comparison possible
        if self._prev_gray is None:
            self._prev_gray = gray
            return False

        # Compute difference
        delta = cv2.absdiff(self._prev_gray, gray)
        thresh = cv2.threshold(delta, self.threshold, 255, cv2.THRESH_BINARY)[1]

        # Calculate changed area percentage
        changed_pixels = np.count_nonzero(thresh)
        total_pixels = thresh.shape[0] * thresh.shape[1]
        changed_percent = (changed_pixels / total_pixels) * 100

        # Update previous frame
        self._prev_gray = gray

        return changed_percent >= self.min_area_percent

    def reset(self):
        """Reset detector state."""
        self._prev_gray = None
```

**Step 2: Verify module imports**

Run: `cd backend && python -c "from motion import MotionDetector; print('OK')"`
Expected: "OK"

**Step 3: Commit**

```bash
git add backend/motion.py && git commit -m "feat: add motion detection module"
```

---

## Task 5: State Machine and Recording

**Files:**
- Create: `backend/state.py`

**Step 1: Create state machine module**

```python
import os
import threading
import time
from datetime import datetime
from enum import Enum
from pathlib import Path

from camera import get_camera
from motion import MotionDetector


class CameraState(Enum):
    STREAMING = "streaming"
    MONITORING = "monitoring"
    RECORDING = "recording"


class CameraStateMachine:
    def __init__(
        self,
        recordings_dir: str = "recordings",
        recording_duration: float = 30.0,
        presence_timeout: float = 5.0,
    ):
        self.recordings_dir = Path(recordings_dir)
        self.recordings_dir.mkdir(exist_ok=True)

        self.recording_duration = recording_duration
        self.presence_timeout = presence_timeout

        self._state = CameraState.MONITORING
        self._viewer_count = 0
        self._last_viewer_time = 0.0
        self._lock = threading.Lock()
        self._motion_detector = MotionDetector()
        self._monitor_thread: threading.Thread | None = None
        self._running = False

    @property
    def state(self) -> CameraState:
        with self._lock:
            return self._state

    @property
    def viewer_count(self) -> int:
        with self._lock:
            return self._viewer_count

    def viewer_connected(self):
        with self._lock:
            self._viewer_count += 1
            self._last_viewer_time = time.time()
            if self._state == CameraState.MONITORING:
                self._state = CameraState.STREAMING

    def viewer_disconnected(self):
        with self._lock:
            self._viewer_count = max(0, self._viewer_count - 1)
            if self._viewer_count == 0:
                self._last_viewer_time = time.time()

    def start(self):
        self._running = True
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()

    def stop(self):
        self._running = False
        if self._monitor_thread:
            self._monitor_thread.join(timeout=2.0)

    def _monitor_loop(self):
        camera = get_camera()

        while self._running:
            with self._lock:
                current_state = self._state
                viewer_count = self._viewer_count
                time_since_viewer = time.time() - self._last_viewer_time

            # State transitions
            if current_state == CameraState.STREAMING:
                if viewer_count == 0 and time_since_viewer >= self.presence_timeout:
                    with self._lock:
                        self._state = CameraState.MONITORING
                        self._motion_detector.reset()
                time.sleep(0.5)

            elif current_state == CameraState.MONITORING:
                if viewer_count > 0:
                    with self._lock:
                        self._state = CameraState.STREAMING
                    continue

                # Check for motion
                frame = camera.capture_frame()
                if self._motion_detector.detect(frame):
                    with self._lock:
                        self._state = CameraState.RECORDING
                    self._record()
                else:
                    time.sleep(0.1)

            elif current_state == CameraState.RECORDING:
                # Recording handled by _record(), just wait
                time.sleep(0.1)

    def _record(self):
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        filepath = self.recordings_dir / f"{timestamp}.mp4"

        camera = get_camera()
        camera.record_video(str(filepath), self.recording_duration)

        with self._lock:
            # After recording, check if viewer connected during recording
            if self._viewer_count > 0:
                self._state = CameraState.STREAMING
            else:
                self._state = CameraState.MONITORING
                self._motion_detector.reset()

    def get_recordings(self) -> list[dict]:
        recordings = []
        for f in sorted(self.recordings_dir.glob("*.mp4"), reverse=True):
            stat = f.stat()
            recordings.append({
                "id": f.stem,
                "filename": f.name,
                "timestamp": f.stem.replace("_", " ").replace("-", ":", 2),
                "size": stat.st_size,
            })
        return recordings


# Singleton
_state_machine: CameraStateMachine | None = None


def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
```

**Step 2: Verify module imports**

Run: `cd backend && python -c "from state import CameraStateMachine, CameraState; print('OK')"`
Expected: "OK"

**Step 3: Commit**

```bash
git add backend/state.py && git commit -m "feat: add state machine with recording"
```

---

## Task 6: Integrate State Machine with Endpoints

**Files:**
- Modify: `backend/main.py`

**Step 1: Update main.py to use state machine**

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from camera import get_camera
from state import get_state_machine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: initialize camera and state machine
    get_camera()
    get_state_machine()
    yield
    # Shutdown
    get_state_machine().stop()
    get_camera().stop()


app = FastAPI(title="Cat Cam", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _generate_mjpeg():
    state_machine = get_state_machine()
    state_machine.viewer_connected()

    try:
        camera = get_camera()
        for frame in camera.stream_frames():
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
    finally:
        state_machine.viewer_disconnected()


@app.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": len(sm.get_recordings()),
    }


@app.get("/recordings")
def list_recordings():
    return get_state_machine().get_recordings()


@app.get("/recordings/{recording_id}")
def get_recording(recording_id: str):
    sm = get_state_machine()
    filepath = sm.recordings_dir / f"{recording_id}.mp4"
    if not filepath.exists():
        return {"error": "Recording not found"}, 404
    return FileResponse(
        filepath,
        media_type="video/mp4",
        filename=filepath.name,
    )
```

**Step 2: Verify server starts with all endpoints**

Run: `cd backend && timeout 3 uvicorn main:app --host 0.0.0.0 --port 8000 &; sleep 2; curl -s http://localhost:8000/status; pkill -f uvicorn || true`
Expected: JSON with mode, viewer_count, recording_count

**Step 3: Commit**

```bash
git add backend/main.py && git commit -m "feat: integrate state machine with API endpoints"
```

---

## Task 7: Frontend Setup

**Files:**
- Create: `frontend/package.json`
- Create: `frontend/tsconfig.json`
- Create: `frontend/vite.config.ts`
- Create: `frontend/index.html`
- Create: `frontend/src/main.tsx`
- Create: `frontend/src/App.tsx`
- Create: `frontend/src/index.css`

**Step 1: Create package.json**

```json
{
  "name": "cat-cam-frontend",
  "private": true,
  "version": "0.0.1",
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "tsc && vite build",
    "preview": "vite preview"
  },
  "dependencies": {
    "react": "^18.3.1",
    "react-dom": "^18.3.1"
  },
  "devDependencies": {
    "@types/react": "^18.3.3",
    "@types/react-dom": "^18.3.0",
    "@vitejs/plugin-react": "^4.3.1",
    "typescript": "^5.5.3",
    "vite": "^5.4.0"
  }
}
```

**Step 2: Create tsconfig.json**

```json
{
  "compilerOptions": {
    "target": "ES2020",
    "useDefineForClassFields": true,
    "lib": ["ES2020", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "skipLibCheck": true,
    "moduleResolution": "bundler",
    "allowImportingTsExtensions": true,
    "resolveJsonModule": true,
    "isolatedModules": true,
    "noEmit": true,
    "jsx": "react-jsx",
    "strict": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "noFallthroughCasesInSwitch": true
  },
  "include": ["src"]
}
```

**Step 3: Create vite.config.ts**

```typescript
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
```

**Step 4: Create index.html**

```html
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>Cat Cam</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

**Step 5: Create src/main.tsx**

```tsx
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
```

**Step 6: Create src/App.tsx**

```tsx
function App() {
  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
      </header>
      <main>
        <p>Loading...</p>
      </main>
    </div>
  );
}

export default App;
```

**Step 7: Create src/index.css**

```css
* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: #1a1a1a;
  color: #fff;
  min-height: 100vh;
}

.app {
  max-width: 800px;
  margin: 0 auto;
  padding: 1rem;
}

header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1rem;
  padding-bottom: 1rem;
  border-bottom: 1px solid #333;
}

header h1 {
  font-size: 1.5rem;
}
```

**Step 8: Install dependencies**

Run: `cd frontend && npm install`
Expected: Packages installed successfully

**Step 9: Verify build works**

Run: `cd frontend && npm run build`
Expected: Build completes without errors

**Step 10: Commit**

```bash
git add frontend/ && git commit -m "feat: initialize React frontend with Vite"
```

---

## Task 8: Live Feed Component

**Files:**
- Create: `frontend/src/components/LiveFeed.tsx`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/index.css`

**Step 1: Create LiveFeed component**

```tsx
import { useEffect, useState } from "react";

interface Status {
  mode: string;
  viewer_count: number;
  recording_count: number;
}

function LiveFeed() {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchStatus = async () => {
      try {
        const res = await fetch("/api/status");
        const data = await res.json();
        setStatus(data);
      } catch {
        setError("Failed to connect to camera");
      }
    };

    fetchStatus();
    const interval = setInterval(fetchStatus, 5000);
    return () => clearInterval(interval);
  }, []);

  return (
    <div className="live-feed">
      <div className="feed-header">
        <span className="status-indicator">
          {status?.mode === "streaming" && <span className="dot live" />}
          {status?.mode === "monitoring" && <span className="dot monitoring" />}
          {status?.mode === "recording" && <span className="dot recording" />}
          {status?.mode ?? "connecting..."}
        </span>
      </div>
      <div className="feed-container">
        {error ? (
          <div className="feed-error">{error}</div>
        ) : (
          <img
            src="/api/stream"
            alt="Live camera feed"
            className="feed-image"
          />
        )}
      </div>
    </div>
  );
}

export default LiveFeed;
```

**Step 2: Update App.tsx**

```tsx
import LiveFeed from "./components/LiveFeed";

function App() {
  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
      </header>
      <main>
        <LiveFeed />
      </main>
    </div>
  );
}

export default App;
```

**Step 3: Add styles to index.css**

Append to `frontend/src/index.css`:

```css
.live-feed {
  margin-bottom: 2rem;
}

.feed-header {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 0.5rem;
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 0.875rem;
  text-transform: capitalize;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.dot.live {
  background: #22c55e;
  box-shadow: 0 0 8px #22c55e;
}

.dot.monitoring {
  background: #eab308;
}

.dot.recording {
  background: #ef4444;
  animation: pulse 1s infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}

.feed-container {
  background: #000;
  border-radius: 8px;
  overflow: hidden;
  aspect-ratio: 16/9;
  display: flex;
  align-items: center;
  justify-content: center;
}

.feed-image {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.feed-error {
  color: #ef4444;
  padding: 2rem;
}
```

**Step 4: Verify build**

Run: `cd frontend && npm run build`
Expected: Build succeeds

**Step 5: Commit**

```bash
git add frontend/src/ && git commit -m "feat: add live feed component"
```

---

## Task 9: Recording List Component

**Files:**
- Create: `frontend/src/components/RecordingList.tsx`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/index.css`

**Step 1: Create RecordingList component**

```tsx
import { useEffect, useState } from "react";

interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
}

interface Props {
  onSelect: (recording: Recording) => void;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTimeAgo(timestamp: string): string {
  const date = new Date(timestamp.replace(" ", "T"));
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  return `${Math.floor(diffHours / 24)}d ago`;
}

function RecordingList({ onSelect }: Props) {
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchRecordings = async () => {
      try {
        const res = await fetch("/api/recordings");
        const data = await res.json();
        setRecordings(data);
      } catch (err) {
        console.error("Failed to fetch recordings:", err);
      } finally {
        setLoading(false);
      }
    };

    fetchRecordings();
    const interval = setInterval(fetchRecordings, 30000);
    return () => clearInterval(interval);
  }, []);

  if (loading) {
    return <div className="recordings-loading">Loading recordings...</div>;
  }

  if (recordings.length === 0) {
    return (
      <div className="recordings-empty">
        No recordings yet. Motion-triggered recordings will appear here.
      </div>
    );
  }

  return (
    <div className="recordings">
      <h2>Recordings</h2>
      <ul className="recording-list">
        {recordings.map((rec) => (
          <li key={rec.id} className="recording-item">
            <button onClick={() => onSelect(rec)} className="recording-button">
              <span className="recording-icon">📹</span>
              <span className="recording-info">
                <span className="recording-time">{rec.timestamp}</span>
                <span className="recording-meta">
                  {formatTimeAgo(rec.timestamp)} · {formatSize(rec.size)}
                </span>
              </span>
              <span className="recording-play">▶</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default RecordingList;
```

**Step 2: Update App.tsx**

```tsx
import { useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";

interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
}

function App() {
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(
    null
  );

  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
      </header>
      <main>
        <LiveFeed />
        <RecordingList onSelect={setSelectedRecording} />
        {selectedRecording && (
          <div className="modal-overlay" onClick={() => setSelectedRecording(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-header">
                <h3>{selectedRecording.timestamp}</h3>
                <button onClick={() => setSelectedRecording(null)}>✕</button>
              </div>
              <video
                src={`/api/recordings/${selectedRecording.id}`}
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

**Step 3: Add styles to index.css**

Append to `frontend/src/index.css`:

```css
.recordings {
  margin-top: 2rem;
}

.recordings h2 {
  font-size: 1.25rem;
  margin-bottom: 1rem;
}

.recordings-loading,
.recordings-empty {
  color: #888;
  padding: 1rem;
  text-align: center;
}

.recording-list {
  list-style: none;
}

.recording-item {
  margin-bottom: 0.5rem;
}

.recording-button {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 1rem;
  padding: 0.75rem 1rem;
  background: #2a2a2a;
  border: 1px solid #333;
  border-radius: 8px;
  color: #fff;
  cursor: pointer;
  transition: background 0.2s;
}

.recording-button:hover {
  background: #333;
}

.recording-icon {
  font-size: 1.5rem;
}

.recording-info {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
}

.recording-time {
  font-weight: 500;
}

.recording-meta {
  font-size: 0.875rem;
  color: #888;
}

.recording-play {
  font-size: 1.25rem;
  color: #888;
}

.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.8);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1rem;
  z-index: 100;
}

.modal {
  background: #1a1a1a;
  border-radius: 12px;
  overflow: hidden;
  max-width: 100%;
  max-height: 100%;
}

.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 1rem;
  border-bottom: 1px solid #333;
}

.modal-header h3 {
  font-size: 1rem;
}

.modal-header button {
  background: none;
  border: none;
  color: #888;
  font-size: 1.25rem;
  cursor: pointer;
}

.modal-video {
  max-width: 100%;
  max-height: 70vh;
  display: block;
}
```

**Step 4: Verify build**

Run: `cd frontend && npm run build`
Expected: Build succeeds

**Step 5: Commit**

```bash
git add frontend/src/ && git commit -m "feat: add recording list and video playback"
```

---

## Task 10: Serve Frontend from Backend

**Files:**
- Modify: `backend/main.py`

**Step 1: Add static file serving**

Update imports and add static file handling at the end of `backend/main.py`:

```python
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from camera import get_camera
from state import get_state_machine


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_camera()
    get_state_machine()
    yield
    get_state_machine().stop()
    get_camera().stop()


app = FastAPI(title="Cat Cam", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _generate_mjpeg():
    state_machine = get_state_machine()
    state_machine.viewer_connected()

    try:
        camera = get_camera()
        for frame in camera.stream_frames():
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
    finally:
        state_machine.viewer_disconnected()


@app.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": len(sm.get_recordings()),
    }


@app.get("/recordings")
def list_recordings():
    return get_state_machine().get_recordings()


@app.get("/recordings/{recording_id}")
def get_recording(recording_id: str):
    sm = get_state_machine()
    filepath = sm.recordings_dir / f"{recording_id}.mp4"
    if not filepath.exists():
        return {"error": "Recording not found"}, 404
    return FileResponse(
        filepath,
        media_type="video/mp4",
        filename=filepath.name,
    )


# Serve frontend static files
FRONTEND_DIR = Path(__file__).parent.parent / "frontend" / "dist"

if FRONTEND_DIR.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")

    @app.get("/{path:path}")
    def serve_frontend(path: str):
        file_path = FRONTEND_DIR / path
        if file_path.exists() and file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(FRONTEND_DIR / "index.html")
```

**Step 2: Update frontend vite.config.ts for production**

```typescript
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/stream": "http://localhost:8000",
      "/status": "http://localhost:8000",
      "/recordings": "http://localhost:8000",
    },
  },
});
```

**Step 3: Rebuild frontend**

Run: `cd frontend && npm run build`
Expected: Build succeeds, creates dist/ folder

**Step 4: Commit**

```bash
git add backend/main.py frontend/vite.config.ts && git commit -m "feat: serve frontend from backend"
```

---

## Task 11: Create Run Script

**Files:**
- Create: `run.sh`

**Step 1: Create startup script**

```bash
#!/bin/bash
set -e

cd "$(dirname "$0")"

echo "Building frontend..."
cd frontend
npm run build
cd ..

echo "Starting Cat Cam server..."
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000
```

**Step 2: Make executable**

Run: `chmod +x run.sh`

**Step 3: Commit**

```bash
git add run.sh && git commit -m "feat: add startup script"
```

---

## Task 12: Final Integration Test

**Step 1: Build frontend**

Run: `cd frontend && npm run build`
Expected: Build succeeds

**Step 2: Start server**

Run: `cd backend && uvicorn main:app --host 0.0.0.0 --port 8000`
Expected: Server starts on port 8000

**Step 3: Test in browser**

Open: `http://<pi-ip>:8000`
Expected: See live camera feed and empty recordings list

**Step 4: Test motion recording**

- Close browser tab
- Wave hand in front of camera
- Wait 35 seconds
- Open browser again
Expected: Recording appears in list, can play it

**Step 5: Final commit**

```bash
git add -A && git commit -m "chore: final cleanup" --allow-empty
```

---

## Summary

12 tasks total:
1. Backend project setup
2. Camera module
3. MJPEG streaming endpoint
4. Motion detection module
5. State machine and recording
6. Integrate state machine with endpoints
7. Frontend setup
8. Live feed component
9. Recording list component
10. Serve frontend from backend
11. Create run script
12. Final integration test
