"""Recording routes served from the archive.

The same paths a node serves, under /cameras/{camera_id}/, answered from
archive.db and the clips directory instead of a Pi. Plus one route a node
can't serve: GET /recordings across every camera.

Paging accepts both the archive's keyset cursor and the frontend's
before=<timestamp>, so RecordingList works against jupiter unchanged and
the all-cameras feed can use the cursor.

Saving writes jupiter first and then forwards to the Pi so its cleanup
keeps the copy; a Pi failure is logged, not surfaced. Delete is 405:
retention is the delete policy here.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from catcam.api.range_response import IMMUTABLE_CACHE, range_file_response
from catcam.archive.index import epoch
from catcam.archive.sync import DETECTIONS_NAME, FRAME_NAME, THUMBNAIL_NAME
from catcam.recordings.storage import safe_recording_dir

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_LIMIT = 200


class SavedUpdate(BaseModel):
    saved: bool


def _camera(request: Request, camera_id: str) -> dict[str, Any] | None:
    return request.app.state.cameras_by_id.get(camera_id)


def _not_found(what: str = "Recording") -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": f"{what} not found"})


def _clip_dir(request: Request, camera_id: str, rid: str) -> Path | None:
    camera_dir = request.app.state.config.clips_dir / camera_id
    clip_dir = safe_recording_dir(camera_dir, rid)
    if clip_dir is None or not clip_dir.is_dir():
        return None
    return clip_dir


def _api_row(row: dict[str, Any], camera_name: str) -> dict[str, Any]:
    """An archive row in the node's /recordings shape, plus the camera."""
    return {
        "id": row["id"],
        "filename": "video.mp4",
        "timestamp": row["timestamp"],
        "size": row["size"],
        "has_thumbnail": True,
        "has_human": row["has_human"],
        "has_cat": row["has_cat"],
        "analyzed": row["analyzed"],
        "saved": row["saved"],
        "camera_id": row["camera_id"],
        "camera_name": camera_name,
    }


def _before_ts(before: str | None) -> int | None:
    if not before:
        return None
    try:
        return epoch(before)
    except ValueError:
        return None


def _page(
    request: Request,
    *,
    camera_id: str | None,
    limit: int,
    before: str | None,
    cursor: str | None,
    subject: str | None,
    saved: bool | None,
) -> dict[str, Any]:
    names = {c["id"]: c.get("name", c["id"]) for c in request.app.state.cameras}
    limit = max(1, min(limit, MAX_LIMIT))
    with request.app.state.open_index() as index:
        try:
            rows, next_cursor = index.page(
                cursor=cursor or None,
                before_ts=_before_ts(before),
                camera_id=camera_id,
                subject=subject,
                saved=saved,
                limit=limit,
            )
        except ValueError:
            rows, next_cursor = [], None
    return {
        "recordings": [_api_row(r, names.get(r["camera_id"], r["camera_id"])) for r in rows],
        "has_more": next_cursor is not None,
        "next_cursor": next_cursor,
    }


@router.get("/recordings")
def list_all_recordings(
    request: Request,
    limit: int = 20,
    before: str | None = None,
    cursor: str | None = None,
    subject: str | None = None,
    saved: bool | None = None,
):
    """Every camera's clips in one feed, newest first."""
    return _page(
        request, camera_id=None, limit=limit, before=before, cursor=cursor, subject=subject, saved=saved
    )


@router.get("/cameras/{camera_id}/recordings")
def list_camera_recordings(
    request: Request,
    camera_id: str,
    limit: int = 20,
    before: str | None = None,
    cursor: str | None = None,
    subject: str | None = None,
    saved: bool | None = None,
):
    if _camera(request, camera_id) is None:
        return _not_found("Camera")
    return _page(
        request, camera_id=camera_id, limit=limit, before=before, cursor=cursor, subject=subject, saved=saved
    )


@router.delete("/cameras/{camera_id}/recordings")
def delete_recordings(camera_id: str):
    return JSONResponse(
        status_code=405,
        content={"error": "The archive keeps clips by retention; delete them on the camera instead"},
    )


@router.post("/cameras/{camera_id}/recordings/{recording_id}/saved")
async def set_recording_saved(request: Request, camera_id: str, recording_id: str, body: SavedUpdate):
    camera = _camera(request, camera_id)
    if camera is None:
        return _not_found("Camera")
    with request.app.state.open_index() as index:
        row = index.set_saved(camera_id, recording_id, body.saved)
    if row is None:
        return _not_found()
    # Forward so the Pi's own cleanup keeps (or releases) its copy. The
    # archive's flag is already written; a Pi that's off just misses it.
    forward = getattr(request.app.state, "forward_saved", None)
    if forward is not None:
        try:
            await forward(camera, recording_id, body.saved)
        except Exception as exc:  # noqa: BLE001 - best effort by design
            logger.warning("%s: could not forward saved=%s for %s: %s", camera_id, body.saved, recording_id, exc)
    return _api_row(row, camera.get("name", camera_id))


@router.get("/cameras/{camera_id}/recordings/{recording_id}/thumbnail")
def get_thumbnail(request: Request, camera_id: str, recording_id: str):
    clip_dir = _clip_dir(request, camera_id, recording_id)
    if clip_dir is None:
        return _not_found()
    path = clip_dir / THUMBNAIL_NAME
    if not path.is_file():
        return _not_found("Thumbnail")
    return FileResponse(path, media_type="image/jpeg", headers=IMMUTABLE_CACHE)


@router.get("/cameras/{camera_id}/recordings/{recording_id}/detections")
def get_detections(request: Request, camera_id: str, recording_id: str):
    clip_dir = _clip_dir(request, camera_id, recording_id)
    if clip_dir is None:
        return _not_found()
    path = clip_dir / DETECTIONS_NAME
    if not path.is_file():
        return JSONResponse(status_code=404, content={"error": "Not yet analyzed"})
    try:
        return JSONResponse(content=json.loads(path.read_text()))
    except ValueError:
        logger.warning("%s/%s: unreadable detections.json", camera_id, recording_id)
        return JSONResponse(status_code=404, content={"error": "Not yet analyzed"})


@router.get("/cameras/{camera_id}/recordings/{recording_id}/frames/{filename}")
def get_frame(request: Request, camera_id: str, recording_id: str, filename: str):
    clip_dir = _clip_dir(request, camera_id, recording_id)
    if clip_dir is None:
        return _not_found()
    name = Path(filename).name
    if not FRAME_NAME.match(name):
        return _not_found("Frame")
    path = clip_dir / "frames" / name
    if not path.is_file():
        return _not_found("Frame")
    return FileResponse(path, media_type="image/jpeg", headers=IMMUTABLE_CACHE)


@router.get("/cameras/{camera_id}/recordings/{recording_id}")
def get_recording(request: Request, camera_id: str, recording_id: str):
    clip_dir = _clip_dir(request, camera_id, recording_id)
    if clip_dir is None:
        return _not_found()
    path = clip_dir / "video.mp4"
    try:
        stat_result = path.stat()
    except FileNotFoundError:
        return _not_found()
    return range_file_response(
        path,
        request.headers.get("range"),
        media_type="video/mp4",
        filename=f"{recording_id}.mp4",
        stat_result=stat_result,
    )
