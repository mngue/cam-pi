from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path

from fastapi.responses import FileResponse, Response, StreamingResponse

#: Thumbnails and detection frames are immutable at a given URL. The thumbnail
#: URL carries a ?v= key that flips exactly once, when analysis promotes a
#: better frame (see recordingThumbnailUrl in frontend/src/api/mediaUrls.ts), and
#: frames/*.jpg are named for their frame index and never rewritten. Without
#: this the list pays a revalidation round trip per thumbnail on every load.
#: Lives here, not in the recordings route, so the camera-free server on
#: jupiter can share it without importing the state machine.
IMMUTABLE_CACHE = {"Cache-Control": "public, max-age=31536000, immutable"}


#: Range bodies go out through a sync generator wrapped in
#: iterate_in_threadpool, so every chunk costs a threadpool hop. Starlette's
#: 64 KiB default means ~350 hops for a 22 MB clip on a Pi that is also encoding
#: H.264 and sampling for motion. 256 KiB cuts that by four with no downside:
#: the reads are sequential and the socket buffers absorb the larger writes.
CHUNK_SIZE = 256 * 1024


class RangeNotSatisfiable(ValueError):
    pass


def _parse_byte_range(value: str, file_size: int) -> tuple[int, int] | None:
    if not value.startswith("bytes=") or "," in value:
        return None

    range_value = value.removeprefix("bytes=").strip()
    try:
        start_value, end_value = range_value.split("-", maxsplit=1)
    except (TypeError, ValueError):
        return None

    if not start_value:
        try:
            suffix_length = int(end_value)
        except ValueError:
            return None
        if suffix_length <= 0 or file_size == 0:
            raise RangeNotSatisfiable
        return max(file_size - suffix_length, 0), file_size - 1

    try:
        start = int(start_value)
        end = int(end_value) if end_value else file_size - 1
    except ValueError:
        return None
    if start < 0 or start >= file_size or end < start:
        raise RangeNotSatisfiable
    return start, min(end, file_size - 1)


def _read_file_range(path: Path, start: int, end: int) -> Iterator[bytes]:
    remaining = end - start + 1
    with path.open("rb") as file:
        file.seek(start)
        while remaining:
            chunk = file.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def range_file_response(
    path: Path,
    range_header: str | None,
    *,
    media_type: str,
    filename: str,
    stat_result: os.stat_result,
) -> Response:
    file_size = stat_result.st_size
    full_response = FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        stat_result=stat_result,
    )
    full_response.headers["Accept-Ranges"] = "bytes"

    if not range_header:
        return full_response

    try:
        byte_range = _parse_byte_range(range_header, file_size)
    except RangeNotSatisfiable:
        return Response(
            status_code=416,
            headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes */{file_size}"},
        )

    if byte_range is None:
        return full_response

    start, end = byte_range
    headers = dict(full_response.headers)
    headers.update(
        {
            "content-range": f"bytes {start}-{end}/{file_size}",
            "content-length": str(end - start + 1),
        }
    )
    return StreamingResponse(
        _read_file_range(path, start, end),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )
