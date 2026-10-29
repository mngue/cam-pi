"""The FastAPI app jupiter serves the UI from.

    uvicorn catcam.server.app:app --host 0.0.0.0 --port 8100

Every API router is included before mount_static_frontend: its
GET /{path:path} catch-all shadows anything registered after it.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from catcam.api.middleware import IPAllowlistMiddleware
from catcam.api.static import mount_static_frontend
from catcam.archive.config import ArchiveConfig, load_archive_config
from catcam.archive.index import ArchiveIndex
from catcam.monitoring.health import recent_error_handler
from catcam.server import archive_routes, ingest, relay, status

logger = logging.getLogger(__name__)

# /status reports recent errors from this handler; the Pi app attaches it
# the same way. Without this jupiter's list would always be empty.
_root_logger = logging.getLogger()
if recent_error_handler not in _root_logger.handlers:
    _root_logger.addHandler(recent_error_handler)


def create_app(config: ArchiveConfig, cameras: list[dict[str, Any]]) -> FastAPI:
    """Build the app for a config and camera list. Tests pass their own."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # One client for every relayed request; streams need an unbounded
        # read timeout, the rest a short one, so each call sets its own.
        app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
        app.state.forward_delete = lambda camera, ids: relay.forward_delete(app.state.http, camera, ids)
        # A server restart kills any upload mid-file; its staging is junk.
        ingest.remove_stale_staging(config)
        logger.info("serving %d camera(s) from %s", len(cameras), config.data_dir)
        yield
        await app.state.http.aclose()

    app = FastAPI(title="Cat Cam (jupiter)", lifespan=lifespan)
    app.state.config = config
    app.state.cameras = cameras
    app.state.cameras_by_id = {c["id"]: c for c in cameras}

    @contextmanager
    def open_index():
        # A connection per request: SQLite connections aren't shared across
        # threads, and FastAPI runs sync routes in a thread pool. Opening is
        # cheap and the WAL lets maintain and analyze write underneath.
        index = ArchiveIndex(config.db_path)
        try:
            yield index
        finally:
            index.close()

    app.state.open_index = open_index

    app.add_middleware(IPAllowlistMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(status.router)
    app.include_router(archive_routes.router)
    app.include_router(relay.router)
    app.include_router(ingest.router)

    # An API path no router claimed must not fall through to the SPA
    # catch-all below and come back as index.html with a 200: the frontend
    # would try to parse it as JSON, and a probe would read it as a hit.
    # Every path a node serves and jupiter doesn't at its root (/settings,
    # /resources/*, /stream...) is listed too: the feed view's Stats and
    # Settings buttons call them on jupiter's root.
    @app.api_route("/ingest/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    @app.api_route("/cameras/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE"])
    @app.api_route("/recordings/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE"])
    @app.api_route("/settings", methods=["GET", "PATCH"])
    @app.api_route("/resources/{rest:path}", methods=["GET"])
    @app.api_route("/stream", methods=["GET"])
    @app.api_route("/stream/stop", methods=["POST"])
    @app.api_route("/snapshot", methods=["GET"])
    def _unknown_api_path(rest: str = "") -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": "Not served by the archive"})

    mount_static_frontend(app)
    return app


def __getattr__(name: str) -> Any:
    # `uvicorn catcam.server.app:app` resolves this lazily, so a broken
    # config.json refuses to start the server, while importing the module
    # (tests, the boundary check) needs no config at all.
    if name == "app":
        config, cameras = load_archive_config()
        return create_app(config, cameras)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
