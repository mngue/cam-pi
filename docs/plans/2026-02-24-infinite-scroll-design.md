# Infinite Scroll for Recordings — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Replace client-side pagination with server-side cursor-based pagination and infinite scroll.

**Architecture:** Backend `GET /recordings` gains `limit` and `before` query params, returns `{recordings, has_more}`. Frontend uses IntersectionObserver on a sentinel div to trigger loading more items. Zero new dependencies.

**Tech Stack:** Python/FastAPI (backend), React/TypeScript (frontend), IntersectionObserver API

---

### Task 1: Add pagination params to backend `get_recordings()`

**Files:**
- Modify: `backend/state.py:258-276` (`get_recordings` method)

**Step 1: Update `get_recordings()` signature and implementation**

```python
def get_recordings(self, limit: int = 0, before: str | None = None) -> list[dict]:
    recordings = []
    for f in sorted(self.recordings_dir.glob("*.mp4"), reverse=True):
        stat = f.stat()
        try:
            dt = datetime.strptime(f.stem, "%Y-%m-%d_%H-%M-%S")
            timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            timestamp = f.stem
        recordings.append(
            {
                "id": f.stem,
                "filename": f.name,
                "timestamp": timestamp,
                "size": stat.st_size,
                "has_thumbnail": f.with_suffix(".jpg").exists(),
            }
        )

    if before:
        recordings = [r for r in recordings if r["timestamp"] < before]

    if limit > 0:
        return recordings[: limit + 1]  # extra item to determine has_more
    return recordings
```

Note: Returns `limit + 1` items when limit is set. The API layer uses this to determine `has_more` and slices to `limit`.

**Step 2: Verify the `/status` endpoint still works**

The `/status` endpoint at `backend/main.py:133` calls `len(sm.get_recordings())`. With `limit=0` (default), it returns all recordings — no change needed.

**Step 3: Commit**

```bash
git add backend/state.py
git commit -m "feat: add limit/before params to get_recordings()"
```

---

### Task 2: Update `GET /recordings` API endpoint

**Files:**
- Modify: `backend/main.py:146-148` (`list_recordings` endpoint)

**Step 1: Add query params and return new response shape**

```python
@app.get("/recordings")
def list_recordings(limit: int = 20, before: str | None = None):
    sm = get_state_machine()
    results = sm.get_recordings(limit=limit, before=before)
    has_more = len(results) > limit
    recordings = results[:limit]
    return {"recordings": recordings, "has_more": has_more}
```

**Step 2: Test manually**

```bash
# Start server, then:
curl 'http://localhost:8000/recordings?limit=2' | python -m json.tool
# Should return {"recordings": [...up to 2...], "has_more": true/false}

curl 'http://localhost:8000/recordings?limit=2&before=2026-02-24%2012:00:00' | python -m json.tool
# Should return only recordings before that timestamp
```

**Step 3: Commit**

```bash
git add backend/main.py
git commit -m "feat: add cursor pagination to GET /recordings endpoint"
```

---

### Task 3: Rewrite RecordingList.tsx for infinite scroll

**Files:**
- Modify: `frontend/src/components/RecordingList.tsx` (full rewrite of state/fetch/render logic)

**Step 1: Replace pagination state with infinite scroll state**

Remove: `page` state, `totalPages`, `pageRecordings`, `PAGE_SIZE` constant, pagination JSX block.

Add new state and refs:

```typescript
const [recordings, setRecordings] = useState<Recording[]>([]);
const [loading, setLoading] = useState(true);
const [loadingMore, setLoadingMore] = useState(false);
const [hasMore, setHasMore] = useState(false);
const [selected, setSelected] = useState<Set<string>>(new Set());
const [deleting, setDeleting] = useState(false);
const sentinelRef = useRef<HTMLDivElement>(null);
```

**Step 2: Rewrite fetch logic**

```typescript
const fetchRecordings = useCallback(async (before?: string) => {
  const isLoadMore = !!before;
  if (isLoadMore) setLoadingMore(true);

  try {
    const params = new URLSearchParams({ limit: "20" });
    if (before) params.set("before", before);
    const res = await fetch(`${baseUrl}/recordings?${params}`);
    const data = await res.json();

    if (isLoadMore) {
      setRecordings((prev) => [...prev, ...data.recordings]);
    } else {
      setRecordings(data.recordings);
    }
    setHasMore(data.has_more);
  } catch (err) {
    console.error("Failed to fetch recordings:", err);
  } finally {
    setLoading(false);
    setLoadingMore(false);
  }
}, [baseUrl]);
```

**Step 3: Set up IntersectionObserver**

```typescript
useEffect(() => {
  const sentinel = sentinelRef.current;
  if (!sentinel) return;

  const observer = new IntersectionObserver(
    (entries) => {
      if (entries[0].isIntersecting && hasMore && !loadingMore) {
        const lastRec = recordings[recordings.length - 1];
        if (lastRec) {
          fetchRecordings(lastRec.timestamp);
        }
      }
    },
    { threshold: 0.1 }
  );

  observer.observe(sentinel);
  return () => observer.disconnect();
}, [hasMore, loadingMore, recordings, fetchRecordings]);
```

**Step 4: Update polling to reset list**

```typescript
useEffect(() => {
  fetchRecordings();
  const interval = setInterval(() => fetchRecordings(), 30000);
  return () => clearInterval(interval);
}, [fetchRecordings]);
```

The 30s poll calls `fetchRecordings()` with no cursor — replaces the list with fresh first page.

**Step 5: Update selectAll and deleteSelected**

`selectAll` should operate on all loaded `recordings` (not just a page):

```typescript
const selectAll = () => {
  const allSelected = recordings.every((r) => selected.has(r.id));
  setSelected((prev) => {
    const next = new Set(prev);
    if (allSelected) {
      recordings.forEach((r) => next.delete(r.id));
    } else {
      recordings.forEach((r) => next.add(r.id));
    }
    return next;
  });
};
```

`deleteSelected` should reset and re-fetch after deleting:

```typescript
const deleteSelected = async () => {
  if (selected.size === 0) return;
  setDeleting(true);
  try {
    await fetch(`${baseUrl}/recordings`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Array.from(selected)),
    });
    setSelected(new Set());
    await fetchRecordings(); // reset to first page
  } catch (err) {
    console.error("Failed to delete recordings:", err);
  } finally {
    setDeleting(false);
  }
};
```

**Step 6: Update JSX — remove pagination, add sentinel**

Replace the pagination block and render all `recordings` (not `pageRecordings`):

```tsx
<ul className="recording-list">
  {recordings.map((rec) => (
    <li key={rec.id} className={`recording-item ${selected.has(rec.id) ? "selected" : ""}`}>
      {/* ... same item JSX as before ... */}
    </li>
  ))}
</ul>
{loadingMore && <div className="recordings-loading">Loading more...</div>}
<div ref={sentinelRef} style={{ height: 1 }} />
```

Also update the select-all button to reference `recordings` instead of `pageRecordings`:

```tsx
{recordings.length > 1 && (
  <button className="select-all-button" onClick={selectAll}>
    {recordings.every((r) => selected.has(r.id)) ? "Deselect all" : "Select all"}
  </button>
)}
```

**Step 7: Add `useRef` to imports**

```typescript
import { useCallback, useEffect, useRef, useState } from "react";
```

**Step 8: Commit**

```bash
git add frontend/src/components/RecordingList.tsx
git commit -m "feat: replace pagination with infinite scroll in RecordingList"
```

---

### Task 4: Clean up unused CSS

**Files:**
- Modify: `frontend/src/index.css` (remove pagination styles)

**Step 1: Remove pagination CSS**

Remove the `.pagination`, `.pagination-button`, `.pagination-button:disabled`, and `.pagination-info` rules (lines ~387-413 in `frontend/src/index.css`).

**Step 2: Commit**

```bash
git add frontend/src/index.css
git commit -m "chore: remove unused pagination CSS"
```

---

### Task 5: Manual integration test

**Step 1: Build and run**

```bash
cd frontend && npm run build && cd ..
cd backend && uvicorn main:app --host 0.0.0.0 --port 8000
```

**Step 2: Verify in browser**

- Load the page — first 20 recordings should appear
- Scroll to bottom — more recordings should load automatically
- New recordings from motion detection should appear on next 30s poll
- Multi-select and bulk delete should work, list resets after delete
- If fewer than 20 recordings exist, no loading sentinel should trigger

**Step 3: Commit any fixes if needed**
