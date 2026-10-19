from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel
from fastapi.responses import FileResponse, JSONResponse

from catcam.api.range_response import range_file_response
from catcam.recordings import repository as db
from catcam.recordings.storage import safe_recording_dir
from catcam.recordings.thumbnails import SMALL_THUMBNAIL_NAME
from catcam.recordings.timestamps import to_api, to_stored
from catcam.state import get_state_machine

router = APIRouter()


class SavedUpdate(BaseModel):
    saved: bool

#: Thumbnails and detection frames are immutable at a given URL. The thumbnail
#: URL carries a ?v= key that flips exactly once, when analysis promotes a
#: better frame (see recordingThumbnailUrl in frontend/src/api/mediaUrls.ts), and
#: frames/*.jpg are named for their frame index and never rewritten. Without
#: this the list pays a revalidation round trip per thumbnail on every load.
IMMUTABLE_CACHE = {"Cache-Control": "public, max-age=31536000, immutable"}


@router.get("/recordings")
def list_recordings(
    limit: int = 20,
    before: str | None = None,
    after: str | None = None,
    subject: str | None = None,
    saved: bool | None = None,
):
    sm = get_state_machine()
    results = sm.get_recordings(
        limit=limit,
        before=to_stored(before),
        after=to_stored(after),
        subject=subject,
        saved=saved,
    )
    has_more = len(results) > limit
    recordings = [{**rec, "timestamp": to_api(rec["timestamp"])} for rec in results[:limit]]
    return {"recordings": recordings, "has_more": has_more}


@router.post("/recordings/start")
def start_recording():
    sm = get_state_machine()
    if not sm.start_manual_recording():
        return JSONResponse(status_code=409, content={"error": "Recording already in progress"})
    return JSONResponse(status_code=202, content={"status": "recording"})


@router.delete("/recordings")
def delete_recordings(ids: list[str]):
    sm = get_state_machine()
    deleted, skipped = sm.delete_recordings(ids)
    return {"deleted": deleted, "skipped": skipped}


@router.post("/recordings/{recording_id}/saved")
def set_recording_saved(recording_id: str, body: SavedUpdate):
    """Save (or unsave) a recording. Saved recordings are never deleted."""
    if not db.set_saved(recording_id, body.saved):
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    recording = db.get_recording(recording_id)
    return {**recording, "timestamp": to_api(recording["timestamp"])}


@router.get("/recordings/{recording_id}/thumbnail")
def get_thumbnail(recording_id: str):
    sm = get_state_machine()
    rec_dir = safe_recording_dir(sm.recordings_dir, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    # The list paints these into an 80px box, so serve the downscaled copy when
    # there is one. Recordings written before it existed fall back to the full
    # frame; scripts/shrink_thumbnails.py backfills them.
    filepath = rec_dir / SMALL_THUMBNAIL_NAME
    if not filepath.exists():
        filepath = rec_dir / "thumbnail.jpg"
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Thumbnail not found"})
    return FileResponse(
        filepath,
        media_type="image/jpeg",
        headers=IMMUTABLE_CACHE,
    )


@router.get("/recordings/{recording_id}/detections")
def get_detections(recording_id: str):
    sm = get_state_machine()
    rec_dir = safe_recording_dir(sm.recordings_dir, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    payload = db.get_recording_detections(recording_id)
    if payload is None:
        return JSONResponse(status_code=404, content={"error": "Not yet analyzed"})
    return JSONResponse(content=payload)


@router.get("/recordings/{recording_id}/frames/{filename}")
def get_detection_frame(recording_id: str, filename: str):
    sm = get_state_machine()
    rec_dir = safe_recording_dir(sm.recordings_dir, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    safe_name = Path(filename).name
    frame_path = rec_dir / "frames" / safe_name
    if not frame_path.exists():
        return JSONResponse(status_code=404, content={"error": "Frame not found"})
    return FileResponse(frame_path, media_type="image/jpeg", headers=IMMUTABLE_CACHE)


@router.get("/recordings/{recording_id}")
def get_recording(recording_id: str, request: Request):
    sm = get_state_machine()
    rec_dir = safe_recording_dir(sm.recordings_dir, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    filepath = rec_dir / "video.mp4"
    try:
        stat_result = filepath.stat()
    except FileNotFoundError:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    return range_file_response(
        filepath,
        request.headers.get("range"),
        media_type="video/mp4",
        filename=f"{recording_id}.mp4",
        stat_result=stat_result,
    )
