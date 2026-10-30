"""The Pi's half of phase 4: push each finished clip to jupiter.

A daemon thread (worker.py) drains the queue in recordings.db (rows with
uploaded_at NULL) through jupiter's /ingest routes (client.py), configured
by the top-level "upload" block of config.json (config.py). A Pi with no
such block runs none of this.

This package never imports catcam.camera or catcam.state: the worker takes
the viewer count as a callable and the repository functions as given, so
tests run it against the real ingest app with no camera.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

_worker: Any = None
_worker_lock = threading.Lock()


def notify_new_clip() -> None:
    """Wake the worker after a recording lands. A no-op with no worker."""
    worker = _worker
    if worker is not None:
        worker.wake()


def upload_status() -> dict[str, Any]:
    """The /status upload block."""
    worker = _worker
    return worker.status() if worker is not None else {"enabled": False}


def start_worker(worker: Any) -> None:
    global _worker
    with _worker_lock:
        _worker = worker
    worker.start()


def stop_worker() -> None:
    global _worker
    with _worker_lock:
        worker, _worker = _worker, None
    if worker is not None:
        worker.stop()
