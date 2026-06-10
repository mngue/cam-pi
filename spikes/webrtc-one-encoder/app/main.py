from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(title="WebRTC One-Encoder Spike")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return "<h1>WebRTC One-Encoder Spike</h1>"
