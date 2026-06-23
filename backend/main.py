import base64
import json
import logging
import os
import secrets
import socket
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime

from fastapi.requests import Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

import db
from camera import get_camera
from catcam.config.settings import get_settings
from catcam.monitoring.health import recent_error_handler
from state import get_state_machine

CAMERAS_FILE = Path(__file__).parent / "cameras.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# Keep our modules at DEBUG, quiet noisy third-party loggers
logging.getLogger("state").setLevel(logging.DEBUG)
logging.getLogger("camera").setLevel(logging.DEBUG)
logging.getLogger("picamera2").setLevel(logging.WARNING)
logging.getLogger("libcamera").setLevel(logging.WARNING)

root_logger = logging.getLogger()
if recent_error_handler not in root_logger.handlers:
    root_logger.addHandler(recent_error_handler)


def _load_cameras() -> list[dict]:
    if CAMERAS_FILE.exists():
        try:
            return json.loads(CAMERAS_FILE.read_text())
        except json.JSONDecodeError:
            return []
    return []


async def _check_camera_health():
    log = logging.getLogger(__name__)
    cameras = _load_cameras()
    if not cameras:
        log.debug("No cameras.json found, running as single camera")
        return

    log.info("Checking health of %d configured camera(s)...", len(cameras))
    async with httpx.AsyncClient(timeout=5.0) as client:
        for cam in cameras:
            name = cam.get("name", cam.get("id", "unknown"))
            url = cam.get("url", "")
            if not url:
                log.info("  %-20s (local)  OK", name)
                continue
            try:
                resp = await client.get(f"{url}/status")
                resp.raise_for_status()
                data = resp.json()
                log.info("  %-20s %s  OK  mode=%s", name, url, data.get("mode"))
            except Exception as e:
                log.warning("  %-20s %s  UNREACHABLE  %s", name, url, e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_camera()
    get_state_machine()
    await _check_camera_health()
    yield
    get_state_machine().stop()
    get_camera().stop()
    db.close_db()


_AUTH_USER = os.environ.get("CAMERA_USER", "admin")
_AUTH_PASS = os.environ.get("CAMERA_PASS", "")


class BasicAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not _AUTH_PASS:
            return await call_next(request)
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:]).decode()
                user, _, password = decoded.partition(":")
                if secrets.compare_digest(user, _AUTH_USER) and secrets.compare_digest(password, _AUTH_PASS):
                    return await call_next(request)
            except Exception:
                pass
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Cat Cam"'},
        )


app = FastAPI(title="Cat Cam", lifespan=lifespan)

app.add_middleware(BasicAuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _safe_recording_id(sm, recording_id: str) -> Path | None:
    """Return the recording subdirectory path if recording_id is safe (no path traversal).

    Resolves the candidate path and checks it is a direct child of recordings_dir,
    defending against percent-encoded ``../`` or other traversal attempts.
    Returns None if the ID would escape the recordings directory.
    """
    recordings_root = sm.recordings_dir.resolve()
    candidate = (sm.recordings_dir / recording_id).resolve()
    # Must be exactly one level below recordings_dir, not a sibling or ancestor
    if candidate.parent != recordings_root:
        return None
    return candidate


def _generate_mjpeg():
    state_machine = get_state_machine()
    camera = get_camera()
    state_machine.viewer_connected()

    try:
        camera.start()
        for frame in camera.stream_frames():
            state_machine.viewer_heartbeat()
            yield (b"--frame\r\n" b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
    finally:
        state_machine.viewer_disconnected()


@app.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.post("/stream/stop")
def stop_stream():
    sm = get_state_machine()
    sm.viewer_disconnected()
    return {"status": "ok"}


@app.get("/snapshot")
def snapshot():
    camera = get_camera()
    camera.start()
    frame = camera.capture_frame()
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Content-Disposition": f'attachment; filename="catcam-{timestamp}.jpg"'},
    )


@app.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": len(sm.get_recordings()),
        "health": sm.get_health(),
    }


@app.get("/resources/summary")
def get_resource_summary(hours: int = 24):
    sm = get_state_machine()
    return sm.get_resource_summary(hours=hours)


@app.get("/resources/daily-report")
def get_daily_resource_report(date: str | None = None):
    sm = get_state_machine()
    return sm.get_daily_resource_report(date=date)


@app.get("/cameras")
def list_cameras():
    cameras = _load_cameras()
    if cameras:
        return cameras
    hostname = socket.gethostname()
    return [{"id": hostname, "name": hostname, "url": ""}]


@app.get("/recordings")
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


@app.post("/recordings/start")
def start_recording():
    sm = get_state_machine()
    if not sm.start_manual_recording():
        return JSONResponse(status_code=409, content={"error": "Recording already in progress"})
    return JSONResponse(status_code=202, content={"status": "recording"})


@app.delete("/recordings")
def delete_recordings(ids: list[str]):
    sm = get_state_machine()
    deleted = sm.delete_recordings(ids)
    return {"deleted": deleted}


@app.get("/recordings/{recording_id}/thumbnail")
def get_thumbnail(recording_id: str):
    sm = get_state_machine()
    rec_dir = _safe_recording_id(sm, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    filepath = rec_dir / "thumbnail.jpg"
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Thumbnail not found"})
    return FileResponse(filepath, media_type="image/jpeg")


@app.get("/recordings/{recording_id}/detections")
def get_detections(recording_id: str):
    sm = get_state_machine()
    rec_dir = _safe_recording_id(sm, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    payload = db.get_recording_detections(recording_id)
    if payload is None:
        return JSONResponse(status_code=404, content={"error": "Not yet analyzed"})
    return JSONResponse(content=payload)


@app.get("/recordings/{recording_id}/frames/{filename}")
def get_detection_frame(recording_id: str, filename: str):
    sm = get_state_machine()
    rec_dir = _safe_recording_id(sm, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    # Use Path.name to prevent path traversal within the frames subdirectory
    safe_name = Path(filename).name
    frame_path = rec_dir / "frames" / safe_name
    if not frame_path.exists():
        return JSONResponse(status_code=404, content={"error": "Frame not found"})
    return FileResponse(frame_path, media_type="image/jpeg")


@app.get("/recordings/{recording_id}")
def get_recording(recording_id: str):
    sm = get_state_machine()
    rec_dir = _safe_recording_id(sm, recording_id)
    if rec_dir is None:
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    filepath = rec_dir / "video.mp4"
    if not filepath.exists():
        return JSONResponse(status_code=404, content={"error": "Recording not found"})
    return FileResponse(
        filepath,
        media_type="video/mp4",
        filename=f"{recording_id}.mp4",
    )


@app.get("/settings")
def read_settings():
    return get_settings().to_dict()


@app.patch("/settings")
def update_settings(data: dict):
    errors = get_settings().update(data)
    if errors:
        return JSONResponse(status_code=422, content={"errors": errors})
    if "exposure_value" in data:
        get_camera().set_exposure_value(get_settings().exposure_value)
    return get_settings().to_dict()


# Serve frontend static files
FRONTEND_DIR = Path(__file__).parent.parent / "frontend" / "dist"

if FRONTEND_DIR.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")

    @app.get("/{path:path}")
    def serve_frontend(path: str):
        file_path = FRONTEND_DIR / path
        if file_path.exists() and file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(FRONTEND_DIR / "index.html")
