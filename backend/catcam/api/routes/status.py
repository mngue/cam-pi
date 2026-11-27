from __future__ import annotations

from fastapi import APIRouter

from catcam.config.settings import get_settings
from catcam.monitoring.detection import current_backend
from catcam.recordings import repository as db
from catcam.state import get_state_machine
from catcam.upload import upload_status

router = APIRouter()


@router.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": db.count_recordings(),
        "health": sm.get_health(),
        # "edgetpu" | "cpu" | "disabled", or None while the model is still
        # loading or could not be loaded.
        "inference_backend": current_backend() if get_settings().inference_enabled else "disabled",
        # Phase 4: {enabled: false} on a Pi that doesn't push.
        "upload": upload_status(),
    }
