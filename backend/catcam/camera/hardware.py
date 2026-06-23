from __future__ import annotations

import logging

from picamera2 import Picamera2

logger = logging.getLogger(__name__)

MAX_OUTPUT_WIDTH = 1920


class CameraStartError(RuntimeError):
    """Raised when Picamera2 cannot start for monitoring."""


def _is_unregistered_encoder_stop_error(exc: Exception) -> bool:
    if isinstance(exc, KeyError):
        return True
    message = str(exc).lower()
    return (
        "already stopped" in message
        or "not registered" in message
        or "not running" in message
        or "not started" in message
    )


def _pick_sensor_mode(picam2: Picamera2) -> dict | None:
    """Pick the smallest sensor mode that uses the full sensor (no crop)."""
    native = picam2.camera_properties.get("PixelArraySize", None)
    if not native:
        return None
    full_area = native[0] * native[1]
    # Filter to modes whose crop covers the full sensor
    full_modes = [m for m in picam2.sensor_modes if m["crop_limits"][2] * m["crop_limits"][3] >= full_area]
    if not full_modes:
        return None
    # Pick smallest full-sensor mode (best perf without cropping)
    return min(full_modes, key=lambda m: m["size"][0] * m["size"][1])


def _pick_resolution(picam2: Picamera2, sensor_mode: dict | None = None) -> tuple[int, int]:
    """Use high-quality full-FOV output, capped for reliable MJPEG streaming."""
    props = picam2.camera_properties
    if sensor_mode:
        sw, sh = sensor_mode["size"]
    else:
        sw, sh = props.get("PixelArraySize", (1280, 720))
    scale = min(1.0, MAX_OUTPUT_WIDTH / sw)
    # Keep even dimensions for encoder compatibility.
    w = int((sw * scale) / 2) * 2
    h = int((sh * scale) / 2) * 2
    logger.info(
        "Sensor %s, mode %sx%s, output %sx%s",
        props.get("Model", "unknown"),
        sw,
        sh,
        w,
        h,
    )
    return (w, h)
