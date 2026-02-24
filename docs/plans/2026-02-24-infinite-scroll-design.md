# Infinite Scroll for Recordings

## Summary

Replace client-side pagination in RecordingList with server-side cursor-based pagination and infinite scroll using IntersectionObserver. Zero new dependencies.

## Backend

`GET /recordings` gains optional query params:
- `limit` (int, default 20): max items to return
- `before` (string, optional): timestamp cursor — return recordings older than this value

Response shape changes from bare list to:
```json
{
  "recordings": [...],
  "has_more": true
}
```

Implementation: `get_recordings()` already sorts by timestamp descending. Add filtering where `timestamp < before` when cursor provided. Fetch `limit + 1` to determine `has_more`, return `limit` items.

## Frontend

RecordingList.tsx changes:
- Remove `page`, `totalPages`, pagination buttons
- Add state: `hasMore`, `loadingMore`, `cursor` (timestamp of last item)
- Initial fetch: `GET /recordings?limit=20`
- IntersectionObserver on sentinel `<div>` at list bottom
- When sentinel visible and `hasMore && !loadingMore`: fetch next page with `before={cursor}`, append
- 30s polling resets to first page to pick up new recordings
- After bulk delete, reset and re-fetch from top
- "Select all" applies to loaded items only
