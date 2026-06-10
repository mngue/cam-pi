from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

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


app = FastAPI(title="WebRTC One-Encoder Spike")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
pipeline_controller = PipelineController()


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


@app.post("/pipeline/start")
def start_pipeline() -> dict:
    pipeline_controller.start()
    return pipeline_controller.metrics()


@app.post("/pipeline/stop")
def stop_pipeline() -> dict:
    pipeline_controller.stop()
    return pipeline_controller.metrics()


@app.get("/metrics")
def metrics() -> dict:
    return pipeline_controller.metrics()


@app.post("/webrtc/offer", response_model=WebRTCAnswer)
def webrtc_offer(offer: WebRTCOffer) -> dict:
    try:
        return pipeline_controller.create_answer(offer.sdp)
    except PipelineError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/webrtc/disconnect")
def webrtc_disconnect() -> dict:
    return pipeline_controller.disconnect_peer()
