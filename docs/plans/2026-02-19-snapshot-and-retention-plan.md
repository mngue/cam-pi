# Snapshot Button & Recording Retention Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add a snapshot download button to the live feed and auto-delete recordings older than 30 days.

**Architecture:** Backend gets two small additions: a `/snapshot` GET endpoint and age-based cleanup in the existing `_free_disk_space()`. Frontend adds a toolbar below the live feed with pause and snapshot buttons.

**Tech Stack:** Python/FastAPI, React/TypeScript, CSS

---

### Task 1: Add `/snapshot` endpoint

**Files:**
- Modify: `backend/main.py`

**Step 1: Add the endpoint**

Add this endpoint after the `/stream/stop` endpoint (after line 69):

```python
@app.get("/snapshot")
def snapshot():
    camera = get_camera()
    camera.start()
    frame = camera.capture_frame()
    timestamp = __import__("datetime").datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Content-Disposition": f'attachment; filename="catcam-{timestamp}.jpg"'},
    )
```

Also add `Response` to the FastAPI imports at the top:
```python
from fastapi.responses import FileResponse, Response, StreamingResponse
```

**Step 2: Test manually**

Run: `curl -o /tmp/test-snapshot.jpg http://localhost:8000/snapshot && file /tmp/test-snapshot.jpg`
Expected: JPEG image data

**Step 3: Commit**

```bash
git add backend/main.py
git commit -m "feat: add /snapshot endpoint for still frame download"
```

---

### Task 2: Add recording retention policy

**Files:**
- Modify: `backend/state.py`

**Step 1: Add `retention_days` parameter**

In `CameraStateMachine.__init__`, add parameter after `ntfy_topic`:
```python
        retention_days: int = 30,
```
And store it:
```python
        self.retention_days = retention_days
```

**Step 2: Add age-based cleanup to `_free_disk_space`**

Replace the `_free_disk_space` method with:

```python
    def _free_disk_space(self, min_bytes: int = 1_073_741_824):
        """Delete oldest recordings if free disk space is below 1 GB,
        and delete any recordings older than retention_days."""
        recordings = sorted(self.recordings_dir.glob("*.mp4"))

        # Age-based cleanup
        if self.retention_days > 0:
            now = datetime.now()
            for recording in list(recordings):
                try:
                    dt = datetime.strptime(recording.stem, "%Y-%m-%d_%H-%M-%S")
                    if (now - dt).days > self.retention_days:
                        logger.info("Retention: deleting %s (older than %d days)", recording.name, self.retention_days)
                        recording.unlink()
                        thumb = recording.with_suffix(".jpg")
                        if thumb.exists():
                            thumb.unlink()
                        recordings.remove(recording)
                except ValueError:
                    continue

        # Space-based cleanup
        while recordings:
            free = shutil.disk_usage(self.recordings_dir).free
            if free >= min_bytes:
                break
            oldest = recordings.pop(0)
            logger.warning(
                "Low disk space (%d MB free), deleting %s",
                free // 1_048_576,
                oldest.name,
            )
            oldest.unlink()
            thumb = oldest.with_suffix(".jpg")
            if thumb.exists():
                thumb.unlink()
```

**Step 3: Commit**

```bash
git add backend/state.py
git commit -m "feat: add 30-day recording retention policy"
```

---

### Task 3: Add toolbar to LiveFeed component

**Files:**
- Modify: `frontend/src/components/LiveFeed.tsx`

**Step 1: Add snapshot handler and toolbar**

Add a `handleSnapshot` function inside the component (after `handleResume`):

```typescript
  const handleSnapshot = async () => {
    try {
      const res = await fetch("/snapshot");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `catcam-${Date.now()}.jpg`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.error("Snapshot failed:", err);
    }
  };
```

**Step 2: Add toolbar to JSX**

After the `<div className="feed-container">...</div>` closing tag, add:

```tsx
        {isLive && (
          <div className="feed-toolbar">
            <button className="toolbar-button" onClick={stopStream} title="Pause">
              ❚❚
            </button>
            <button className="toolbar-button" onClick={handleSnapshot} title="Save snapshot">
              📷
            </button>
          </div>
        )}
```

**Step 3: Commit**

```bash
git add frontend/src/components/LiveFeed.tsx
git commit -m "feat: add toolbar with pause and snapshot buttons to live feed"
```

---

### Task 4: Style the toolbar

**Files:**
- Modify: `frontend/src/index.css`

**Step 1: Add toolbar styles**

Add after the `.feed-paused` / `.resume-button:hover` block (after line 143):

```css
.feed-toolbar {
  display: flex;
  justify-content: center;
  gap: 1rem;
  padding: 0.5rem;
  background: #2a2a2a;
  border-radius: 0 0 8px 8px;
}

.toolbar-button {
  padding: 0.5rem 1.25rem;
  font-size: 1.25rem;
  color: #fff;
  background: #333;
  border: 1px solid #444;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.2s;
}

.toolbar-button:hover {
  background: #444;
}
```

**Step 2: Commit**

```bash
git add frontend/src/index.css
git commit -m "style: add toolbar styles for live feed controls"
```

---

### Task 5: Add `/snapshot` to Vite dev proxy

**Files:**
- Modify: `frontend/vite.config.ts`

**Step 1: Check current proxy config and add `/snapshot`**

Add `/snapshot` to the proxy configuration alongside the existing proxied routes.

**Step 2: Commit**

```bash
git add frontend/vite.config.ts
git commit -m "chore: proxy /snapshot to backend in dev server"
```

---

### Task 6: Build and verify

**Step 1: Build frontend**

Run: `cd frontend && npm run build`
Expected: Build succeeds

**Step 2: Manual verification**

- Open the app, confirm toolbar appears below live feed with pause and snapshot buttons
- Click snapshot, confirm JPEG downloads
- Click pause in toolbar, confirm stream pauses
- Hover over feed, confirm hover pause hint still works
- Click feed to pause, confirm it still works

**Step 3: Final commit (if any fixups needed)**
