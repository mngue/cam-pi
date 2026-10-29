"""Routes only a Pi can answer, relayed under /cameras/{camera_id}/.

The live stream, snapshot, status, settings, manual recording and resource
history come from the camera node itself. jupiter forwards them over one
shared httpx.AsyncClient so the browser has a single origin.

The stream relay is one upstream connection per browser viewer, with no
fan-out: the Pi counts viewers by open /stream connections, and that count
drives both its own idle-to-monitoring transition and its upload pause. A shared upstream would report one viewer for any number
of browsers. Bytes pass through untouched, chunk by chunk, and the upstream
is closed in `finally` the moment the browser goes.

A Pi that can't be reached answers 502 with {error: "<name> is unreachable"};
the archive-backed routes for that camera keep working regardless.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

logger = logging.getLogger(__name__)

router = APIRouter()

#: Headers copied from the Pi's reply. Hop-by-hop headers and lengths are
#: left to Starlette, which sets them for the body it actually sends.
PASSED_HEADERS = ("content-type", "cache-control", "content-disposition")

REQUEST_TIMEOUT = httpx.Timeout(10.0)
#: A stream has no end; connect quickly, then read forever.
STREAM_TIMEOUT = httpx.Timeout(10.0, read=None)


def _camera(request: Request, camera_id: str) -> dict[str, Any] | None:
    return request.app.state.cameras_by_id.get(camera_id)


def _unreachable(camera: dict[str, Any], exc: Exception) -> JSONResponse:
    name = camera.get("name", camera["id"])
    logger.warning("%s: unreachable: %s", camera["id"], exc)
    return JSONResponse(status_code=502, content={"error": f"{name} is unreachable"})


def _upstream_url(camera: dict[str, Any], path: str) -> str:
    return camera["url"].rstrip("/") + path


def _passed_headers(response: httpx.Response) -> dict[str, str]:
    return {k: response.headers[k] for k in PASSED_HEADERS if k in response.headers}


async def forward(
    request: Request,
    camera: dict[str, Any],
    method: str,
    path: str,
    *,
    json: Any | None = None,
) -> Response:
    """Send one request to the Pi and hand its reply back as is."""
    http: httpx.AsyncClient = request.app.state.http
    try:
        upstream = await http.request(
            method,
            _upstream_url(camera, path),
            params=dict(request.query_params),
            json=json,
            timeout=REQUEST_TIMEOUT,
        )
    except httpx.HTTPError as exc:
        return _unreachable(camera, exc)
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=_passed_headers(upstream),
    )


async def forward_delete(http: httpx.AsyncClient, camera: dict[str, Any], ids: list[str]) -> None:
    """The hook archive_routes calls after deleting clips on jupiter, so the
    Pi frees its copies and never uploads them. Best effort: the Pi's own
    saved rule still applies, and a Pi that's off keeps its copies until
    its own cleanup."""
    response = await http.request(
        "DELETE", _upstream_url(camera, "/recordings"), json=ids, timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()


@router.get("/cameras/{camera_id}/stream")
async def stream(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    http: httpx.AsyncClient = request.app.state.http
    url = _upstream_url(camera, "/stream")
    # Open the upstream here, not inside the generator, so a Pi that's off
    # becomes a 502 rather than an empty 200 the <img> would show as broken.
    try:
        upstream_cm = http.stream("GET", url, params=dict(request.query_params), timeout=STREAM_TIMEOUT)
        upstream = await upstream_cm.__aenter__()
    except httpx.HTTPError as exc:
        return _unreachable(camera, exc)
    if upstream.status_code != 200:
        body = await upstream.aread()
        await upstream_cm.__aexit__(None, None, None)
        return Response(content=body, status_code=upstream.status_code, headers=_passed_headers(upstream))

    return StreamingResponse(
        _stream_body(camera, upstream, upstream_cm), status_code=200, headers=_passed_headers(upstream)
    )


async def _stream_body(camera: dict[str, Any], upstream: Any, upstream_cm: Any) -> AsyncIterator[bytes]:
    """Pass the Pi's stream through, and close the upstream exactly once
    whether the browser leaves, the Pi dies, or the stream ends."""
    try:
        async for chunk in upstream.aiter_bytes():
            yield chunk
    except httpx.HTTPError as exc:
        # The Pi went away mid-stream. The browser's <img> sees the body
        # end and reconnects; a traceback per occurrence helps nobody.
        logger.info("%s: stream from the camera ended: %s", camera["id"], exc)
    finally:
        # The browser went away (or the Pi did): release the Pi's viewer.
        await upstream_cm.__aexit__(None, None, None)


@router.post("/cameras/{camera_id}/stream/stop")
async def stop_stream(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    return await forward(request, camera, "POST", "/stream/stop")


@router.get("/cameras/{camera_id}/snapshot")
async def snapshot(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    return await forward(request, camera, "GET", "/snapshot")


@router.get("/cameras/{camera_id}/status")
async def status(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    http: httpx.AsyncClient = request.app.state.http
    try:
        upstream = await http.get(_upstream_url(camera, "/status"), timeout=REQUEST_TIMEOUT)
        upstream.raise_for_status()
        body = upstream.json()
    except (httpx.HTTPError, ValueError) as exc:
        return _unreachable(camera, exc)
    with request.app.state.open_index() as index:
        stats = {s["camera_id"]: s for s in index.stats()}.get(camera_id)
    # The frontend's per-camera view reads *this* status to decide whether
    # delete controls apply; it has to know it's on the archive.
    body["role"] = "archive"
    body["archive"] = {
        "clips": stats["count"] if stats else 0,
        "last_sync_at": stats["last_success_at"] if stats else None,
    }
    return body


@router.get("/cameras/{camera_id}/settings")
async def get_settings(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    return await forward(request, camera, "GET", "/settings")


@router.patch("/cameras/{camera_id}/settings")
async def patch_settings(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "Body must be JSON"})
    return await forward(request, camera, "PATCH", "/settings", json=body)


@router.post("/cameras/{camera_id}/recordings/start")
async def start_recording(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    return await forward(request, camera, "POST", "/recordings/start")


@router.get("/cameras/{camera_id}/resources/summary")
async def resource_summary(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    return await forward(request, camera, "GET", "/resources/summary")


@router.get("/cameras/{camera_id}/resources/daily-report")
async def daily_report(request: Request, camera_id: str):
    camera = _camera(request, camera_id)
    if camera is None:
        return JSONResponse(status_code=404, content={"error": "Camera not found"})
    return await forward(request, camera, "GET", "/resources/daily-report")
