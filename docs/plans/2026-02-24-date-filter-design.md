# Date/Time Range Filter — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add date/time range filtering with quick presets to the recordings list.

**Architecture:** Backend `GET /recordings` gains an `after` param to complement existing `before`. Frontend adds a filter bar with two `datetime-local` inputs and preset buttons. Filter params flow through the existing infinite scroll fetch logic. Zero new dependencies.

**Tech Stack:** Python/FastAPI (backend), React/TypeScript (frontend), native `<input type="datetime-local">`

---

### Task 1: Add `after` param to backend

**Files:**
- Modify: `backend/state.py:258-282` (`get_recordings` method)
- Modify: `backend/main.py:146-152` (`list_recordings` endpoint)

**Step 1: Update `get_recordings()` to accept `after`**

In `backend/state.py`, change the method signature and add filtering:

```python
def get_recordings(self, limit: int = 0, before: str | None = None, after: str | None = None) -> list[dict]:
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

    if after:
        recordings = [r for r in recordings if r["timestamp"] > after]
    if before:
        recordings = [r for r in recordings if r["timestamp"] < before]

    if limit > 0:
        return recordings[: limit + 1]
    return recordings
```

**Step 2: Update `list_recordings` endpoint to pass `after` through**

In `backend/main.py`:

```python
@app.get("/recordings")
def list_recordings(limit: int = 20, before: str | None = None, after: str | None = None):
    sm = get_state_machine()
    results = sm.get_recordings(limit=limit, before=before, after=after)
    has_more = len(results) > limit
    recordings = results[:limit]
    return {"recordings": recordings, "has_more": has_more}
```

**Step 3: Commit**

```bash
git add backend/state.py backend/main.py
git commit -m "feat: add after param to GET /recordings for date range filtering"
```

---

### Task 2: Add filter state and logic to RecordingList.tsx

**Files:**
- Modify: `frontend/src/components/RecordingList.tsx`

**Step 1: Add filter state**

After the existing state declarations (line ~37), add:

```typescript
const [filterFrom, setFilterFrom] = useState("");
const [filterTo, setFilterTo] = useState("");
```

**Step 2: Update `fetchRecordings` to include filter params**

The `fetchRecordings` callback needs access to the filter values. Use refs to avoid adding them to the dependency array (same pattern as `recordingsRef`):

```typescript
const filterFromRef = useRef("");
const filterToRef = useRef("");
filterFromRef.current = filterFrom;
filterToRef.current = filterTo;
```

Update `fetchRecordings` to include filter params in the request:

```typescript
const fetchRecordings = useCallback(async (before?: string) => {
  const isLoadMore = !!before;
  if (isLoadMore) setLoadingMore(true);

  try {
    const params = new URLSearchParams({ limit: "20" });
    if (before) params.set("before", before);
    // Apply date filter — convert datetime-local format to API format
    const fromVal = filterFromRef.current;
    const toVal = filterToRef.current;
    if (fromVal) params.set("after", fromVal.replace("T", " "));
    if (toVal) params.set("before", toVal.replace("T", " "));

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

Note: When both a scroll cursor `before` and a filter `toVal` are set, the scroll cursor takes precedence since it's always older (earlier) than the filter `to` value. The `after` filter param is always sent alongside. However, there's a subtlety: the first fetch for a filtered view should use the filter's `to` as `before`, and subsequent scroll fetches use the cursor. Fix this by only setting `before` from `toVal` when it's NOT a load-more call:

```typescript
if (before) {
  params.set("before", before);
} else if (toVal) {
  params.set("before", toVal.replace("T", " "));
}
if (fromVal) params.set("after", fromVal.replace("T", " "));
```

**Step 3: Add `applyFilter` and `clearFilter` handlers**

```typescript
const applyFilter = (from: string, to: string) => {
  setFilterFrom(from);
  setFilterTo(to);
  setRecordings([]);
  setLoading(true);
  // fetchRecordings will pick up new filter values via refs on next call
  // Use setTimeout to let refs update before fetching
  setTimeout(() => fetchRecordings(), 0);
};

const clearFilter = () => {
  applyFilter("", "");
};
```

**Step 4: Add preset helpers**

```typescript
const presetToday = () => {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  applyFilter(toDatetimeLocal(start), "");
};

const presetYesterday = () => {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  applyFilter(toDatetimeLocal(start), toDatetimeLocal(end));
};

const presetLast7Days = () => {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 7);
  applyFilter(toDatetimeLocal(start), "");
};

const presetLast30Days = () => {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 30);
  applyFilter(toDatetimeLocal(start), "");
};
```

Add a helper function (outside the component, near the top of the file):

```typescript
function toDatetimeLocal(date: Date): string {
  const pad = (n: number) => n.toString().padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
```

**Step 5: Commit**

```bash
git add frontend/src/components/RecordingList.tsx
git commit -m "feat: add date filter state and logic to RecordingList"
```

---

### Task 3: Add filter bar JSX and CSS

**Files:**
- Modify: `frontend/src/components/RecordingList.tsx` (JSX)
- Modify: `frontend/src/index.css` (styles)

**Step 1: Add filter bar JSX**

Insert after the `recordings-header` div (after line ~153) and before the select-all button:

```tsx
<div className="recordings-filter">
  <div className="filter-presets">
    <button className={`filter-preset ${filterFrom && !filterTo ? "active" : ""}`} onClick={presetToday}>Today</button>
    <button className="filter-preset" onClick={presetYesterday}>Yesterday</button>
    <button className="filter-preset" onClick={presetLast7Days}>Last 7d</button>
    <button className="filter-preset" onClick={presetLast30Days}>Last 30d</button>
  </div>
  <div className="filter-range">
    <label>
      From
      <input
        type="datetime-local"
        value={filterFrom}
        onChange={(e) => applyFilter(e.target.value, filterTo)}
      />
    </label>
    <label>
      To
      <input
        type="datetime-local"
        value={filterTo}
        onChange={(e) => applyFilter(filterFrom, e.target.value)}
      />
    </label>
    {(filterFrom || filterTo) && (
      <button className="filter-clear" onClick={clearFilter}>Clear</button>
    )}
  </div>
</div>
```

Also update the empty state to show differently when a filter is active. Change the `recordings.length === 0` block:

```tsx
if (recordings.length === 0 && !loading) {
  if (filterFrom || filterTo) {
    return (
      <div className="recordings">
        {/* Re-render filter bar here so user can change/clear filter */}
        <div className="recordings-header"><h2>Recordings</h2></div>
        {filterBarJSX}
        <div className="recordings-empty">No recordings match this filter.</div>
      </div>
    );
  }
  return (
    <div className="recordings-empty">
      No recordings yet. Motion-triggered recordings will appear here.
    </div>
  );
}
```

To avoid duplicating the filter bar JSX, extract it into a variable `filterBarJSX` defined before the return statements.

**Step 2: Add CSS**

Add to `frontend/src/index.css` before the `/* Settings Modal */` comment:

```css
.recordings-filter {
  margin-bottom: 1rem;
}

.filter-presets {
  display: flex;
  gap: 0.5rem;
  margin-bottom: 0.5rem;
  flex-wrap: wrap;
}

.filter-preset {
  background: #333;
  color: #ccc;
  border: 1px solid #555;
  border-radius: 4px;
  padding: 4px 10px;
  font-size: 0.8rem;
  cursor: pointer;
}

.filter-preset:hover {
  background: #444;
}

.filter-preset.active {
  background: #1a6b3a;
  border-color: #2a9d4e;
  color: #fff;
}

.filter-range {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}

.filter-range label {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.8rem;
  color: #aaa;
}

.filter-range input[type="datetime-local"] {
  background: #222;
  color: #ddd;
  border: 1px solid #555;
  border-radius: 4px;
  padding: 4px 6px;
  font-size: 0.8rem;
}

.filter-clear {
  background: #555;
  color: #ddd;
  border: 1px solid #777;
  border-radius: 4px;
  padding: 4px 10px;
  font-size: 0.8rem;
  cursor: pointer;
}

.filter-clear:hover {
  background: #666;
}
```

**Step 3: Commit**

```bash
git add frontend/src/components/RecordingList.tsx frontend/src/index.css
git commit -m "feat: add date/time filter bar with presets to recordings"
```

---

### Task 4: Build and verify

**Step 1: Build frontend**

```bash
cd frontend && npm run build
```

Expected: tsc + vite build succeeds with exit 0.

**Step 2: Verify in browser**

- Filter bar appears between header and recording list
- Preset buttons populate From/To inputs and reload the list
- Manual datetime input works
- Clear button removes filter and shows all recordings
- Infinite scroll works within filtered results
- Empty filter state shows "No recordings match this filter" with the filter bar still visible
- 30s polling respects the active filter

**Step 3: Commit any fixes**
