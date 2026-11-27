"""Recording routes served from the archive.

The same paths a node serves, under /cameras/{camera_id}/, answered from
archive.db and the clips directory instead of a Pi. Plus one route a node
can't serve: GET /recordings across every camera.

Paging accepts both the archive's keyset cursor and the frontend's
before=<timestamp>, so RecordingList works against jupiter unchanged and
the all-cameras feed can use the cursor.

Saving writes jupiter only: since phase 4 jupiter owns the flag, and the
Pi's copy is temporary. Delete tombstones each unsaved clip and removes its
folder, then forwards the ids to the Pi; ingest declines a tombstoned clip,
so a deleted clip never comes back.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from catcam.api.range_response import IMMUTABLE_CACHE, range_file_response
from catcam.archive.index import epoch
from catcam.archive.layout import DETECTIONS_NAME, FRAME_NAME, THUMBNAIL_NAME, is_valid_id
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
    # Only a configured camera: Starlette's {camera_id} matches ".." and
    # uvicorn doesn't normalise dot segments, so an unchecked id would
    # resolve a path beside the clips directory.
    if _camera(request, camera_id) is None:
        return None
    camera_dir = request.app.state.config.clips_dir / camera_id
    clip_dir = safe_recording_dir(camera_dir, rid)
    if clip_dir is None or not clip_dir.is_dir():
        return None
    return clip_dir


def _api_row(row: dict[str, Any], camera_name: str, clips_dir: Path) -> dict[str, Any]:
    """An archive row in the node's /recordings shape, plus the camera."""
    # A clip can arrive without a thumbnail (one from before thumbnails), so
    # say so rather than hand the list a broken <img>.
    has_thumbnail = (clips_dir / row["camera_id"] / row["id"] / THUMBNAIL_NAME).is_file()
    return {
        "id": row["id"],
        "filename": "video.mp4",
        "timestamp": row["timestamp"],
        "size": row["size"],
        "has_thumbnail": has_thumbnail,
        "has_human": row["has_human"],
        "has_cat": row["has_cat"],
        "analyzed": row["analyzed"],
        "saved": row["saved"],
        "camera_id": row["camera_id"],
        "camera_name": camera_name,
    }


class BadBound(ValueError):
    """A before=/after= value that isn't a timestamp."""


def _bound_ts(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return epoch(value)
    except ValueError as exc:
        raise BadBound(str(exc)) from exc


def _page(
    request: Request,
    *,
    camera_id: str | None,
    limit: int,
    before: str | None,
    after: str | None,
    cursor: str | None,
    subject: str | None,
    saved: bool | None,
) -> dict[str, Any] | JSONResponse:
    names = {c["id"]: c.get("name", c["id"]) for c in request.app.state.cameras}
    clips_dir = request.app.state.config.clips_dir
    limit = max(1, min(limit, MAX_LIMIT))
    try:
        before_ts, after_ts = _bound_ts(before), _bound_ts(after)
    except BadBound as exc:
        return JSONResponse(status_code=422, content={"error": f"Bad timestamp bound: {exc}"})
    with request.app.state.open_index() as index:
        try:
            rows, next_cursor = index.page(
                cursor=cursor or None,
                before_ts=before_ts,
                after_ts=after_ts,
                camera_id=camera_id,
                subject=subject,
                saved=saved,
                limit=limit,
            )
        except (ValueError, OverflowError):
            # A cursor that doesn't decode, or one whose ts won't fit SQLite.
            rows, next_cursor = [], None
    return {
        "recordings": [_api_row(r, names.get(r["camera_id"], r["camera_id"]), clips_dir) for r in rows],
        "has_more": next_cursor is not None,
        "next_cursor": next_cursor,
    }


@router.get("/recordings")
def list_all_recordings(
    request: Request,
    limit: int = 20,
    before: str | None = None,
    after: str | None = None,
    cursor: str | None = None,
    subject: str | None = None,
    saved: bool | None = None,
):
    """Every camera's clips in one feed, newest first."""
    return _page(
        request, camera_id=None, limit=limit, before=before, after=after, cursor=cursor,
        subject=subject, saved=saved,
    )


@router.get("/cameras/{camera_id}/recordings")
def list_camera_recordings(
    request: Request,
    camera_id: str,
    limit: int = 20,
    before: str | None = None,
    after: str | None = None,
    cursor: str | None = None,
    subject: str | None = None,
    saved: bool | None = None,
):
    if _camera(request, camera_id) is None:
        return _not_found("Camera")
    return _page(
        request, camera_id=camera_id, limit=limit, before=before, after=after, cursor=cursor,
        subject=subject, saved=saved,
    )


@router.delete("/cameras/{camera_id}/recordings")
async def delete_recordings(request: Request, camera_id: str, ids: list[str]):
    """The node's DELETE /recordings, on the archive: {deleted, skipped}.
    Saved clips are skipped, as on the Pi. Unknown or malformed ids are
    neither deleted nor skipped."""
    camera = _camera(request, camera_id)
    if camera is None:
        return _not_found("Camera")
    camera_dir = request.app.state.config.clips_dir / camera_id
    at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    def delete() -> tuple[list[str], list[str]]:
        deleted: list[str] = []
        skipped: list[str] = []
        with request.app.state.open_index() as index:
            for rid in dict.fromkeys(ids):
                clip_dir = safe_recording_dir(camera_dir, rid) if is_valid_id(rid) else None
                row = index.get(camera_id, rid) if clip_dir is not None else None
                if row is None:
                    continue
                if row["saved"]:
                    skipped.append(rid)
                    continue
                # The tombstone first: if the folder removal fails or is
                # killed, reconcile removes a tombstoned leftover. It takes
                # no archive.lock, which analyze may hold for minutes.
                index.prune(camera_id, rid, reason="user", at=at)
                shutil.rmtree(clip_dir, ignore_errors=True)
                deleted.append(rid)
        return deleted, skipped

    deleted, skipped = await run_in_threadpool(delete)
    if deleted:
        logger.info("%s: deleted %d clip(s) by request", camera_id, len(deleted))
        forward = getattr(request.app.state, "forward_delete", None)
        if forward is not None:
            try:
                await forward(camera, deleted)
            except Exception as exc:  # noqa: BLE001 - best effort by design
                logger.warning("%s: could not forward the delete of %d clip(s): %s", camera_id, len(deleted), exc)
    return {"deleted": deleted, "skipped": skipped}


@router.post("/cameras/{camera_id}/recordings/{recording_id}/saved")
async def set_recording_saved(request: Request, camera_id: str, recording_id: str, body: SavedUpdate):
    camera = _camera(request, camera_id)
    if camera is None:
        return _not_found("Camera")

    def write() -> dict[str, Any] | None:
        with request.app.state.open_index() as index:
            return index.set_saved(camera_id, recording_id, body.saved)

    # A SQLite write can wait busy_timeout (5 s) behind another writer's
    # transaction; off the event loop so every relayed stream doesn't stall.
    row = await run_in_threadpool(write)
    if row is None:
        return _not_found()
    return _api_row(row, camera.get("name", camera_id), request.app.state.config.clips_dir)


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
    # From the tables (phase 3). A clip analyzed on the node and copied
    # before the migration ran has rows only after the next analyze run; until
    # then its detections.json is what there is.
    with request.app.state.open_index() as index:
        has_rows = index.has_detection_rows(camera_id, recording_id)
        payload = index.get_detections(camera_id, recording_id) if has_rows else None
    if payload is not None:
        return JSONResponse(content=payload)
    # No rows: the file, if the old pull copied one (a node-analyzed clip not yet
    # migrated, or a clip the index doesn't know). Else whatever the tables
    # say (an analyzed clip with no detections), else not analyzed.
    path = clip_dir / DETECTIONS_NAME
    if path.is_file():
        try:
            return JSONResponse(content=json.loads(path.read_text()))
        except ValueError:
            logger.warning("%s/%s: unreadable detections.json", camera_id, recording_id)
    with request.app.state.open_index() as index:
        payload = index.get_detections(camera_id, recording_id)
    if payload is None:
        return JSONResponse(status_code=404, content={"error": "Not yet analyzed"})
    return JSONResponse(content=payload)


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
