from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app.gst_pipeline import PipelineController


app = FastAPI(title="WebRTC One-Encoder Spike")
pipeline_controller = PipelineController()


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return "<h1>WebRTC One-Encoder Spike</h1>"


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
