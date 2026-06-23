from __future__ import annotations

import json
import logging
import socket
from pathlib import Path

import httpx

CAMERAS_FILE = Path(__file__).resolve().parents[2] / "cameras.json"

logger = logging.getLogger(__name__)


def load_cameras() -> list[dict]:
    if CAMERAS_FILE.exists():
        try:
            return json.loads(CAMERAS_FILE.read_text())
        except json.JSONDecodeError:
            return []
    return []


def local_camera_fallback() -> list[dict]:
    hostname = socket.gethostname()
    return [{"id": hostname, "name": hostname, "url": ""}]


async def check_camera_health() -> None:
    cameras = load_cameras()
    if not cameras:
        logger.debug("No cameras.json found, running as single camera")
        return

    logger.info("Checking health of %d configured camera(s)", len(cameras))
    async with httpx.AsyncClient(timeout=5.0) as client:
        for cam in cameras:
            name = cam.get("name", cam.get("id", "unknown"))
            url = cam.get("url", "")
            if not url:
                logger.info("  %-20s (local)  OK", name)
                continue
            try:
                resp = await client.get(f"{url}/status")
                resp.raise_for_status()
                data = resp.json()
                logger.info("  %-20s %s  OK  mode=%s", name, url, data.get("mode"))
            except Exception as exc:
                logger.warning("  %-20s %s  UNREACHABLE  %s", name, url, exc)
