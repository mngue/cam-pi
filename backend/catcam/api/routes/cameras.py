from __future__ import annotations

from fastapi import APIRouter

from catcam.config.camera_registry import load_cameras, local_camera_fallback

router = APIRouter()


@router.get("/cameras")
def list_cameras():
    cameras = load_cameras()
    if cameras:
        return cameras
    return local_camera_fallback()
