"""jupiter's real server app on a loopback port, for the Pi-side tests.

httpx 0.27's ASGITransport is async only and the worker uses a sync client,
so the app runs under a real uvicorn in a thread. Loopback is both inside
the allowlist and the camera's upload_from here.
"""

from __future__ import annotations

import socket
import threading
import time

import httpx
import uvicorn

from catcam.server.app import create_app
from tests.test_server_app import make_config


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Jupiter:
    def __init__(self, tmp_path, camera_id: str = "venus", **config_overrides):
        base = make_config(tmp_path / "jupiter")
        self.config = type(base)(**{**base.__dict__, **config_overrides})
        self.cameras = [{"id": camera_id, "name": camera_id, "url": "http://pi:8000", "upload_from": "127.0.0.1"}]
        self.app = create_app(self.config, self.cameras)
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self._server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self) -> "Jupiter":
        self._thread.start()
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                if httpx.get(f"{self.url}/status", timeout=1).status_code == 200:
                    return self
            except httpx.HTTPError:
                time.sleep(0.05)
        raise RuntimeError("test jupiter did not start")

    def __exit__(self, *exc) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)
