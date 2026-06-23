from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import Response, StreamingResponse

from catcam.camera import get_camera
from catcam.state import get_state_machine

router = APIRouter()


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


@router.get("/stream")
def stream():
    return StreamingResponse(
        _generate_mjpeg(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@router.post("/stream/stop")
def stop_stream():
    sm = get_state_machine()
    sm.viewer_disconnected()
    return {"status": "ok"}


@router.get("/snapshot")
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
