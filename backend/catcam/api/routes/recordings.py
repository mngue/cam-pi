from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from catcam.api.range_response import range_file_response
from catcam.recordings import repository as db
from catcam.recordings.storage import safe_recording_dir
from catcam.state import get_state_machine

router = APIRouter()


@router.get("/recordings")
def list_recordings(
    limit: int = 20,
    before: str | None = None,
    after: str | None = None,
    subject: str | None = None,
):
    sm = get_state_machine()
    results = sm.get_recordings(limit=limit, before=before, after=after, subject=subject)
    has_more = len(results) > limit
    recordings = results[:limit]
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
    deleted = sm.delete_recordings(ids)
    return {"deleted": deleted}


@router.get("/recordings/{recording_id}/thumbnail")
def get_thumbnail(recording_id: str):
    sm = get_state_machine()
    rec_dir = safe_recording_dir(sm.recordings_dir, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    filepath = rec_dir / "thumbnail.jpg"
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Thumbnail not found"})
    # Analysis overwrites this file a few seconds after the recording appears,
    # so browsers must revalidate rather than pin the trigger frame.
    return FileResponse(
        filepath,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-cache"},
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
    return FileResponse(frame_path, media_type="image/jpeg")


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
