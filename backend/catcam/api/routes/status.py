from __future__ import annotations

from fastapi import APIRouter

from catcam.state import get_state_machine

router = APIRouter()


@router.get("/status")
def get_status():
    sm = get_state_machine()
    return {
        "mode": sm.state.value,
        "viewer_count": sm.viewer_count,
        "recording_count": len(sm.get_recordings()),
        "health": sm.get_health(),
    }
