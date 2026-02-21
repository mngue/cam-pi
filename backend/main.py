from __future__ import annotations

import json
import logging
import socket
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime

from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from camera import get_camera
from state import get_state_machine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# Keep our modules at DEBUG, quiet noisy third-party loggers
logging.getLogger("state").setLevel(logging.DEBUG)
logging.getLogger("camera").setLevel(logging.DEBUG)
logging.getLogger("picamera2").setLevel(logging.WARNING)
logging.getLogger("libcamera").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_camera()
    get_state_machine()
    yield
    get_state_machine().stop()
    get_camera().stop()


app = FastAPI(title="Cat Cam", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _generate_mjpeg():
    state_machine = get_state_machine()
    camera = get_camera()
    camera.start()
    state_machine.viewer_connected()

    try:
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
    }


CAMERAS_FILE = Path(__file__).parent / "cameras.json"


@app.get("/cameras")
def list_cameras():
    if CAMERAS_FILE.exists():
        try:
            return json.loads(CAMERAS_FILE.read_text())
        except json.JSONDecodeError:
            logging.getLogger(__name__).error("cameras.json is malformed, falling back to single camera")
    hostname = socket.gethostname()
    return [{"id": hostname, "name": hostname, "url": ""}]


@app.get("/recordings")
def list_recordings():
    return get_state_machine().get_recordings()


@app.delete("/recordings")
def delete_recordings(ids: list[str]):
    sm = get_state_machine()
    deleted = []
    for rec_id in ids:
        filepath = sm.recordings_dir / f"{rec_id}.mp4"
        if filepath.exists():
            filepath.unlink()
            thumb = sm.recordings_dir / f"{rec_id}.jpg"
            if thumb.exists():
                thumb.unlink()
            deleted.append(rec_id)
    return {"deleted": deleted}


@app.get("/recordings/{recording_id}/thumbnail")
def get_thumbnail(recording_id: str):
    sm = get_state_machine()
    filepath = sm.recordings_dir / f"{recording_id}.jpg"
    if not filepath.exists():
        return {"error": "Thumbnail not found"}, 404
    return FileResponse(filepath, media_type="image/jpeg")


@app.get("/recordings/{recording_id}")
def get_recording(recording_id: str):
    sm = get_state_machine()
    filepath = sm.recordings_dir / f"{recording_id}.mp4"
    if not filepath.exists():
        return {"error": "Recording not found"}, 404
    return FileResponse(
        filepath,
        media_type="video/mp4",
        filename=filepath.name,
    )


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
