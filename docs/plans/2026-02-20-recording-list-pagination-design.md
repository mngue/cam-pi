# Design: Recording List Pagination

**Date:** 2026-02-20

## Problem

With hundreds of recordings, `RecordingList` renders all items at once, firing a thumbnail request per item. This floods the Pi's API (hundreds of concurrent requests) and degrades performance.

## Solution

Frontend-only pagination in `RecordingList.tsx`. The backend `/recordings` endpoint is unchanged — it returns the full list. The frontend slices the list into pages and only renders the current page, so only ~20 thumbnail requests fire at a time.

## Design

- `PAGE_SIZE = 20` constant in `RecordingList.tsx`
- `page` state (integer, starts at 0)
- Rendered items: `recordings.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)`
- Prev/Next buttons below the list; prev disabled on page 0, next disabled on last page
- Page resets to 0 when `recordings` refreshes (new recordings always visible at top)
- "Select all" scoped to current page only

## Out of Scope

- Server-side pagination (JSON list is small, not worth the complexity)
- Virtual scrolling (more complex, no meaningful benefit at this scale)
- Cross-page multi-select
