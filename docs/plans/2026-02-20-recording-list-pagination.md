# Recording List Pagination Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add frontend-only pagination to `RecordingList` to prevent thumbnail request flooding when hundreds of recordings exist.

**Architecture:** Fetch the full recording list from the backend unchanged. Slice it into pages of 20 in the frontend. Only render the current page's items, so only ~20 thumbnail requests fire at a time.

**Tech Stack:** React 18, TypeScript, existing CSS in `frontend/src/App.css`

---

### Task 1: Add pagination state and slicing to RecordingList

**Files:**
- Modify: `frontend/src/components/RecordingList.tsx`

**Step 1: Add PAGE_SIZE constant and page state**

At the top of `RecordingList.tsx`, after the imports, add:

```typescript
const PAGE_SIZE = 20;
```

Inside the `RecordingList` component, add alongside existing state:

```typescript
const [page, setPage] = useState(0);
```

**Step 2: Reset page to 0 when recordings refresh**

In `fetchRecordings`, after `setRecordings(data)`, add:

```typescript
setPage(0);
```

**Step 3: Slice recordings for current page**

Add this derived value inside the component, before the return:

```typescript
const totalPages = Math.ceil(recordings.length / PAGE_SIZE);
const pageRecordings = recordings.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
```

**Step 4: Replace `recordings.map(...)` with `pageRecordings.map(...)`**

In the JSX, change:
```tsx
{recordings.map((rec) => (
```
to:
```tsx
{pageRecordings.map((rec) => (
```

**Step 5: Scope "Select all" to current page**

Change `selectAll` to:
```typescript
const selectAll = () => {
  if (pageRecordings.every((r) => selected.has(r.id))) {
    setSelected(new Set());
  } else {
    setSelected(new Set(pageRecordings.map((r) => r.id)));
  }
};
```

Change the select-all button condition from `recordings.length > 1` to `pageRecordings.length > 1`, and its label from:
```tsx
{selected.size === recordings.length ? "Deselect all" : "Select all"}
```
to:
```tsx
{pageRecordings.every((r) => selected.has(r.id)) ? "Deselect all" : "Select all"}
```

**Step 6: Add prev/next controls below the `<ul>`**

```tsx
{totalPages > 1 && (
  <div className="pagination">
    <button
      className="pagination-button"
      onClick={() => setPage((p) => p - 1)}
      disabled={page === 0}
    >
      ← Prev
    </button>
    <span className="pagination-info">
      {page + 1} / {totalPages}
    </span>
    <button
      className="pagination-button"
      onClick={() => setPage((p) => p + 1)}
      disabled={page === totalPages - 1}
    >
      Next →
    </button>
  </div>
)}
```

**Step 7: Verify manually**

- Run `make run-no-build` (or `npm run dev` with backend running)
- Open the recordings list — confirm only 20 items render at a time
- Confirm network tab shows ~20 thumbnail requests, not hundreds
- Confirm prev/next navigate correctly
- Confirm a fresh fetch resets to page 0

**Step 8: Commit**

```bash
git add frontend/src/components/RecordingList.tsx
git commit -m "feat: paginate recording list to limit thumbnail requests"
```

---

### Task 2: Style the pagination controls

**Files:**
- Modify: `frontend/src/App.css`

**Step 1: Add pagination styles**

Append to `App.css`:

```css
.pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 12px 0 4px;
}

.pagination-button {
  background: #333;
  color: #fff;
  border: 1px solid #555;
  border-radius: 4px;
  padding: 4px 12px;
  cursor: pointer;
  font-size: 0.85rem;
}

.pagination-button:disabled {
  opacity: 0.35;
  cursor: default;
}

.pagination-info {
  font-size: 0.85rem;
  color: #aaa;
}
```

**Step 2: Verify visually**

- Confirm prev/next buttons match the existing UI style
- Confirm disabled state is visually distinct

**Step 3: Commit**

```bash
git add frontend/src/App.css
git commit -m "style: add pagination controls styling"
```
