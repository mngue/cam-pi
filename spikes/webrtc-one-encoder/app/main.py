from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.gst_pipeline import PipelineController, PipelineError


APP_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = APP_DIR / "templates" / "index.html"
STATIC_DIR = APP_DIR / "static"


class WebRTCOffer(BaseModel):
    sdp: str
    type: Literal["offer"]


class WebRTCAnswer(BaseModel):
    sdp: str
    type: Literal["answer"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    pipeline_controller.stop()


app = FastAPI(title="WebRTC One-Encoder Spike", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
pipeline_controller = PipelineController()


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


@app.post("/pipeline/start")
async def start_pipeline() -> dict:
    await run_in_threadpool(pipeline_controller.start)
    return await run_in_threadpool(pipeline_controller.metrics)


@app.post("/pipeline/stop")
async def stop_pipeline() -> dict:
    await run_in_threadpool(pipeline_controller.stop)
    return await run_in_threadpool(pipeline_controller.metrics)


@app.get("/metrics")
async def metrics() -> dict:
    return await run_in_threadpool(pipeline_controller.metrics)


@app.post("/fake-motion")
async def fake_motion() -> dict:
    try:
        return await run_in_threadpool(pipeline_controller.trigger_fake_motion)
    except PipelineError as exc:
        status_code = 409 if "already running" in str(exc) else 503
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@app.post("/webrtc/offer", response_model=WebRTCAnswer)
async def webrtc_offer(offer: WebRTCOffer, peer_id: str = Query(..., min_length=1)) -> dict:
    peer_id = _validate_peer_id(peer_id)
    try:
        return await run_in_threadpool(
            pipeline_controller.create_answer,
            peer_id,
            offer.sdp,
        )
    except PipelineError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/webrtc/disconnect")
async def webrtc_disconnect(peer_id: str = Query(..., min_length=1)) -> dict:
    peer_id = _validate_peer_id(peer_id)
    await run_in_threadpool(pipeline_controller.disconnect_peer, peer_id)
    return await run_in_threadpool(pipeline_controller.metrics)


def _validate_peer_id(peer_id: str) -> str:
    stripped = peer_id.strip()
    if not stripped:
        raise HTTPException(status_code=400, detail="peer_id must not be blank")
    return stripped
