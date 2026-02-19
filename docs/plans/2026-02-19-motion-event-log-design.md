# Motion Event Log with Thumbnails

## Overview

Save a JPEG thumbnail alongside each motion-triggered recording. Display thumbnails in the recording list UI. The filesystem is the index — a `.jpg` next to a `.mp4` means a motion event with a thumbnail.

## Backend

### Thumbnail capture (state.py)

In `_record()`, save the motion-trigger frame (`frame_b` from detection) as a JPEG thumbnail before starting the recording. Filename matches the recording: `recordings/YYYY-MM-DD_HH-MM-SS.jpg`.

Pass `frame_b` from `_monitor_loop()` into `_record()` so it can write the thumbnail.

### API (main.py)

- `GET /recordings/{id}/thumbnail` — Serve the thumbnail JPEG. Return 404 if no thumbnail exists.
- `GET /recordings` — Include `has_thumbnail: true/false` in each recording's metadata.

### Cleanup (state.py)

- `_free_disk_space()` — Delete `.jpg` alongside `.mp4` when removing oldest recordings.
- `DELETE /recordings` handler — Delete `.jpg` alongside `.mp4`.

## Frontend

### RecordingList.tsx

Show thumbnail as a small image next to each recording entry. Fall back gracefully if no thumbnail exists.

## Files changed

- `backend/state.py` — Save thumbnail in `_record()`, pass frame from `_monitor_loop()`, update `get_recordings()` and `_free_disk_space()`
- `backend/main.py` — Add thumbnail endpoint, update delete handler
- `frontend/src/components/RecordingList.tsx` — Show thumbnails
- `frontend/src/index.css` — Thumbnail styling
