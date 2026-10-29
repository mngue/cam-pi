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
from catcam.server import archive_routes, relay, status

logger = logging.getLogger(__name__)


def create_app(config: ArchiveConfig, cameras: list[dict[str, Any]]) -> FastAPI:
    """Build the app for a config and camera list. Tests pass their own."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # One client for every relayed request; streams need an unbounded
        # read timeout, the rest a short one, so each call sets its own.
        app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(10.0))
        app.state.forward_saved = lambda camera, rid, saved: relay.forward_saved(
            app.state.http, camera, rid, saved
        )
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
        # cheap and the WAL lets the archive sync write underneath.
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

    # An API path no router claimed must not fall through to the SPA
    # catch-all below and come back as index.html with a 200: the frontend
    # would try to parse it as JSON, and a probe would read it as a hit.
    @app.api_route("/cameras/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE"])
    @app.api_route("/recordings/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE"])
    def _unknown_api_path(rest: str) -> JSONResponse:
        return JSONResponse(status_code=404, content={"error": "Not found"})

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
