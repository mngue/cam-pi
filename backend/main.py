from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from camera import get_camera

app = FastAPI(title="Cat Cam")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Track active stream viewers
_viewer_count = 0
_viewer_lock = __import__("threading").Lock()


def _generate_mjpeg():
    global _viewer_count
    with _viewer_lock:
        _viewer_count += 1

    try:
        camera = get_camera()
        for frame in camera.stream_frames():
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
    finally:
        with _viewer_lock:
            _viewer_count -= 1


@app.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/status")
def get_status():
    return {
        "mode": "streaming" if _viewer_count > 0 else "monitoring",
        "viewer_count": _viewer_count,
        "recording_count": 0,
    }
