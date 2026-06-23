from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from catcam.camera import get_camera
from catcam.config.settings import get_settings

router = APIRouter()


@router.get("/settings")
def read_settings():
    return get_settings().to_dict()


@router.patch("/settings")
def update_settings(data: dict):
    errors = get_settings().update(data)
    if errors:
        return JSONResponse(status_code=422, content={"errors": errors})
    if "exposure_value" in data:
        get_camera().set_exposure_value(get_settings().exposure_value)
    return get_settings().to_dict()
