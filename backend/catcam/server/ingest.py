"""Clips pushed by the Pis: the only way a clip reaches the archive.

    POST /ingest/{camera_id}/check                  which of these ids jupiter wants
    PUT  /ingest/{camera_id}/{id}/files/{name}      one file, raw bytes, streamed
    POST /ingest/{camera_id}/{id}/commit            verify, rename into place, index

A request is accepted for a camera only from that camera's own tailnet
address, the upload_from entry on its config.json camera entry. Tailscale
ties an address to the device's key and nothing proxies this server, so
the peer address is the Pi's identity; no secret to store or rotate.
A clip is staged in clips/<camera>/<id>.incoming/, each file through its
own <name>.<random>.part so a retry overlapping a request still being read
never shares a part file. commit writes meta.json, renames the folder into
place without replacing one that exists, and indexes the row with
insert_unless_pruned: a clip deleted on jupiter, even while it was being
uploaded, is never brought back.

One decline rule everywhere: a tombstoned clip, or one outside the
retention window that isn't saved. check answers "decline", PUT and commit
answer 410, and the Pi marks the clip declined. Spec:
docs/superpowers/specs/2026-10-29-jupiter-push-design.md.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import secrets
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import anyio
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex
from catcam.archive.layout import (
    INCOMING_SUFFIX,
    STALE_INCOMING_SECONDS,
    THUMBNAIL_NAME,
    VIDEO_NAME,
    atomic_write_json,
    index_row,
    is_valid_id,
    meta,
)
from catcam.recordings.storage import directory_size, safe_recording_dir

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ingest")

FILE_NAMES = (VIDEO_NAME, THUMBNAIL_NAME)
MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_CHECK_IDS = 200
HASH_CHUNK = 1024 * 1024


class CheckItem(BaseModel):
    id: str
    saved: bool = False


class CheckBody(BaseModel):
    clips: list[CheckItem]


class FileDecl(BaseModel):
    sha256: str
    size: int


class CommitBody(BaseModel):
    timestamp: str
    saved: bool = False
    files: dict[str, FileDecl]


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def _addresses(value: Any) -> list[str]:
    """upload_from is one address, or a list (IPv4 and IPv6)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


def camera_for_peer(cameras_by_id: dict[str, dict[str, Any]], camera_id: str, peer: str | None) -> dict[str, Any] | None:
    """The camera named in the path, if the request comes from its address."""
    camera = cameras_by_id.get(camera_id)
    if camera is None or not peer:
        return None
    try:
        source = ipaddress.ip_address(peer)
    except ValueError:
        return None
    for allowed in _addresses(camera.get("upload_from")):
        try:
            if ipaddress.ip_address(allowed) == source:
                return camera
        except ValueError:
            logger.warning("%s: upload_from %r is not an IP address", camera_id, allowed)
    return None


def _authorize(request: Request, camera_id: str) -> dict[str, Any] | None:
    peer = request.client.host if request.client else None
    return camera_for_peer(request.app.state.cameras_by_id, camera_id, peer)


def _paths(config: ArchiveConfig, camera_id: str, rid: str) -> tuple[Path, Path] | None:
    """The final and staging folders for a clip, or None for a bad id."""
    if not is_valid_id(rid):
        return None
    final = safe_recording_dir(config.clips_dir / camera_id, rid)
    if final is None:
        return None
    return final, final.with_name(rid + INCOMING_SUFFIX)


def _id_ts(rid: str) -> int:
    # The id is the Pi's wall time (New York) and jupiter runs on UTC, so this
    # can be a few hours off. The window is 14 days wide, so that's harmless;
    # commit has the offset-aware timestamp for anything that must be exact.
    return int(datetime.strptime(rid, "%Y-%m-%d_%H-%M-%S").astimezone().timestamp())


def decide(index: ArchiveIndex, config: ArchiveConfig, camera_id: str, rid: str, saved: bool, *, now: datetime) -> str:
    """have, decline or want: the one rule check, PUT and commit share."""
    if index.get(camera_id, rid) is not None:
        return "have"
    if index.is_pruned(camera_id, rid):
        return "decline"
    window_ts = int((now - timedelta(days=config.max_age_days)).timestamp())
    if _id_ts(rid) < window_ts and not saved:
        return "decline"
    return "want"


def remove_stale_staging(config: ArchiveConfig, *, now: float | None = None) -> int:
    """Delete staging folders no upload has touched for an hour."""
    now = time.time() if now is None else now
    removed = 0
    if not config.clips_dir.is_dir():
        return 0
    for camera_dir in config.clips_dir.iterdir():
        if not camera_dir.is_dir():
            continue
        for entry in camera_dir.glob("*" + INCOMING_SUFFIX):
            try:
                if now - entry.stat().st_mtime > STALE_INCOMING_SECONDS:
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
            except FileNotFoundError:
                continue
    if removed:
        logger.info("removed %d abandoned upload(s)", removed)
    return removed


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


@router.post("/{camera_id}/check")
async def check(request: Request, camera_id: str, body: CheckBody):
    if _authorize(request, camera_id) is None:
        return _error(403, "Not this camera's address")
    if len(body.clips) > MAX_CHECK_IDS:
        return _error(422, f"At most {MAX_CHECK_IDS} clips per check")
    if any(_paths(request.app.state.config, camera_id, c.id) is None for c in body.clips):
        return _error(422, "Bad recording id")
    config = request.app.state.config
    now = _now()

    def classify() -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"have": [], "want": [], "decline": []}
        with request.app.state.open_index() as index:
            for clip in body.clips:
                out[decide(index, config, camera_id, clip.id, clip.saved, now=now)].append(clip.id)
        return out

    return await run_in_threadpool(classify)


@router.put("/{camera_id}/{recording_id}/files/{name}")
async def put_file(request: Request, camera_id: str, recording_id: str, name: str):
    if _authorize(request, camera_id) is None:
        return _error(403, "Not this camera's address")
    config: ArchiveConfig = request.app.state.config
    paths = _paths(config, camera_id, recording_id)
    if paths is None or name not in FILE_NAMES:
        return _error(422, "Bad recording id or file name")
    expected = (request.headers.get("x-content-sha256") or "").lower()
    if len(expected) != 64:
        return _error(422, "X-Content-SHA256 is required")
    saved = request.headers.get("x-recording-saved") == "true"

    def gate() -> str:
        with request.app.state.open_index() as index:
            return decide(index, config, camera_id, recording_id, saved, now=_now())

    decision = await run_in_threadpool(gate)
    if decision == "have":
        return _error(409, "Already stored")
    if decision == "decline":
        return _error(410, "Declined")
    config.clips_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(config.clips_dir).free < config.min_free_bytes:
        return _error(507, "jupiter is low on disk")

    _, staging = paths
    staging.mkdir(parents=True, exist_ok=True)
    part = staging / f"{name}.{secrets.token_hex(4)}.part"
    digest = hashlib.sha256()
    size = 0
    try:
        async with await anyio.open_file(part, "wb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise _TooLarge()
                digest.update(chunk)
                await handle.write(chunk)
    except _TooLarge:
        part.unlink(missing_ok=True)
        return _error(413, f"Files are limited to {MAX_FILE_BYTES // 1_048_576} MB")
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if digest.hexdigest() != expected:
        part.unlink(missing_ok=True)
        return _error(422, "SHA-256 mismatch")
    os.replace(part, staging / name)
    return Response(status_code=204)


class _TooLarge(Exception):
    pass


@router.post("/{camera_id}/{recording_id}/commit")
async def commit(request: Request, camera_id: str, recording_id: str, body: CommitBody):
    if _authorize(request, camera_id) is None:
        return _error(403, "Not this camera's address")
    config: ArchiveConfig = request.app.state.config
    paths = _paths(config, camera_id, recording_id)
    if paths is None:
        return _error(422, "Bad recording id")
    try:
        when = datetime.fromisoformat(body.timestamp)
    except ValueError:
        return _error(422, "Bad timestamp")
    if when.tzinfo is None or when.strftime("%Y-%m-%d_%H-%M-%S") != recording_id:
        return _error(422, "The timestamp's wall time must be the id, with an offset")
    if VIDEO_NAME not in body.files or any(n not in FILE_NAMES for n in body.files):
        return _error(422, f"Files must include {VIDEO_NAME} and only {', '.join(FILE_NAMES)}")
    return await run_in_threadpool(_commit, request, config, camera_id, recording_id, body, paths)


def _commit(
    request: Request,
    config: ArchiveConfig,
    camera_id: str,
    rid: str,
    body: CommitBody,
    paths: tuple[Path, Path],
) -> JSONResponse:
    final, staging = paths
    now = _now()
    stored = JSONResponse(status_code=200, content={"status": "stored"})
    with request.app.state.open_index() as index:
        decision = decide(index, config, camera_id, rid, body.saved, now=now)
        if decision != "want":
            shutil.rmtree(staging, ignore_errors=True)
            return stored if decision == "have" else _error(410, "Declined")
        for name, decl in body.files.items():
            path = staging / name
            if not path.is_file() or path.stat().st_size != decl.size or _sha256(path) != decl.sha256.lower():
                return _error(422, f"{name} is missing or doesn't match its declaration")
        archived_at = now.isoformat(timespec="seconds")
        clip = {
            "id": rid,
            "timestamp": body.timestamp,
            "saved": body.saved,
            "analyzed": False,
            "has_cat": False,
            "has_human": False,
        }
        atomic_write_json(staging / "meta.json", meta(camera_id, clip, archived_at))
        for leftover in staging.glob("*.part"):
            leftover.unlink(missing_ok=True)
        try:
            # Never over an existing clip. rename onto a non-empty directory
            # fails on Linux; the one empty case is checked first.
            if final.exists():
                raise FileExistsError(final)
            os.rename(staging, final)
        except OSError:
            # Someone (a concurrent commit) got there first.
            shutil.rmtree(staging, ignore_errors=True)
            return stored
        row = index_row(camera_id, clip, size=directory_size(final), archived_at=archived_at, seen_at=archived_at)
        if index.insert_unless_pruned(row):
            logger.info("%s: stored %s (%d KB)", camera_id, rid, row["size"] // 1024)
            return JSONResponse(status_code=201, content={"status": "stored"})
        if index.is_pruned(camera_id, rid):
            # Deleted while it was uploading: the delete wins.
            shutil.rmtree(final, ignore_errors=True)
            return _error(410, "Declined")
        return stored
