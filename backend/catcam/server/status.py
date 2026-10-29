"""jupiter's own /status and /cameras.

/status is shaped like a node's so the frontend's HealthModal renders it,
with role: "archive" so role-aware components know they're on jupiter. The
health block reuses the node's snapshot builder (psutil, no camera).

/cameras is the config's camera list with each url rewritten to this
server's own /cameras/<id> prefix, built from the request's host so the
same answer is right whether the browser came by `jupiter`, `jupiter.lan`
or a tailnet address.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request

from catcam.monitoring.health import build_health_snapshot, recent_error_handler

router = APIRouter()

STARTED_AT = time.time()


def camera_url(request: Request, camera_id: str) -> str:
    base = str(request.base_url).rstrip("/")
    return f"{base}/cameras/{camera_id}"


@router.get("/cameras")
def list_cameras(request: Request) -> list[dict[str, Any]]:
    cameras = request.app.state.cameras
    return [
        {"id": c["id"], "name": c.get("name", c["id"]), "url": camera_url(request, c["id"])}
        for c in cameras
    ]


@router.get("/status")
def get_status(request: Request) -> dict[str, Any]:
    config = request.app.state.config
    with request.app.state.open_index() as index:
        stats = index.stats()
        total = index.total_bytes()
        pending = index.pending_count()
        day_start = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        analyzed_today = index.analyzed_since(day_start.isoformat(timespec="seconds"))
    latest = max((s["newest"] for s in stats if s["newest"]), default=None)
    health = build_health_snapshot(
        recordings_dir=config.clips_dir if config.clips_dir.exists() else config.data_dir,
        started_at=STARTED_AT,
        now=time.time(),
        audio_available=False,
        last_recording_time=latest,
        recent_errors=recent_error_handler.records(),
    )
    return {
        "role": "archive",
        "mode": "archive",
        "viewer_count": 0,
        "recording_count": sum(s["count"] for s in stats),
        "archive_bytes": total,
        "cameras": stats,
        "health": health,
        "inference_backend": "cpu" if config.model_path.exists() else "disabled",
        "analysis": {"pending": pending, "analyzed_today": analyzed_today},
    }
