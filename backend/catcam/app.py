from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from catcam.api.middleware import IPAllowlistMiddleware
from catcam.api.routes import cameras, recordings, resources, settings, status, stream
from catcam.api.static import mount_static_frontend
from catcam.camera import get_camera
from catcam.config.camera_registry import check_camera_health
from catcam.config.settings import get_settings
from catcam.monitoring.detection import warm_detector
from catcam.monitoring.health import recent_error_handler
from catcam.recordings import repository
from catcam.state import get_state_machine
from catcam import upload
from catcam.upload.client import IngestClient, make_http_client
from catcam.upload.config import load_upload_config
from catcam.upload.worker import UploadWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logging.getLogger("catcam.state").setLevel(logging.DEBUG)
logging.getLogger("catcam.camera").setLevel(logging.DEBUG)
logging.getLogger("picamera2").setLevel(logging.WARNING)
logging.getLogger("libcamera").setLevel(logging.WARNING)

root_logger = logging.getLogger()
if recent_error_handler not in root_logger.handlers:
    root_logger.addHandler(recent_error_handler)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_camera()
    sm = get_state_machine()
    if get_settings().inference_enabled:
        warm_detector()
    upload_config = load_upload_config()
    if upload_config is not None:
        upload.start_worker(
            UploadWorker(
                upload_config,
                IngestClient(upload_config.url, upload_config.camera_id, make_http_client()),
                recordings_dir=sm.recordings_dir,
                viewer_count=lambda: sm.viewer_count,
            )
        )
    await check_camera_health()
    yield
    upload.stop_worker()
    get_state_machine().stop()
    get_camera().stop()
    repository.close_db()


app = FastAPI(title="Cat Cam", lifespan=lifespan)

app.add_middleware(IPAllowlistMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(stream.router)
app.include_router(status.router)
app.include_router(resources.router)
app.include_router(cameras.router)
app.include_router(recordings.router)
app.include_router(settings.router)

mount_static_frontend(app)
