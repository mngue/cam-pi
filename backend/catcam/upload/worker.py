"""The upload worker: a daemon thread that pushes pending clips to jupiter.

Each pass takes the newest pending clips, asks jupiter which it wants
(check), marks the rest, then uploads the wanted ones newest first: hash,
PUT each file, commit, mark. It waits while anyone is watching the live
stream and aborts a transfer between chunks if a viewer appears, because
a Pi 4's MJPEG stream and an upload compete for the same uplink.

Failures are policy, not surprises: jupiter unreachable or out of disk is
a backoff from 30 s to 10 min; jupiter refusing this Pi's address stops
the worker and shows in /status until the service restarts; a clip jupiter
rejects as broken is marked rejected and the queue moves on.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from catcam.recordings import repository
from catcam.recordings.timestamps import to_api
from catcam.upload.client import (
    Aborted,
    AlreadyStored,
    Declined,
    Forbidden,
    IngestClient,
    Rejected,
    Retryable,
    sha256_file,
)
from catcam.upload.config import UploadConfig

logger = logging.getLogger(__name__)

CHECK_BATCH = 200
IDLE_SECONDS = 60.0
VIEWER_POLL_SECONDS = 5.0
BACKOFF_MIN = 30.0
BACKOFF_MAX = 600.0

VIDEO_NAME = "video.mp4"
THUMBNAIL_NAME = "thumbnail_sm.jpg"


class UploadWorker:
    def __init__(
        self,
        config: UploadConfig,
        client: IngestClient,
        *,
        recordings_dir: Path,
        viewer_count: Callable[[], int],
        repo: Any = repository,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = datetime.now,
    ):
        self.config = config
        self.client = client
        self.recordings_dir = Path(recordings_dir)
        self.viewer_count = viewer_count
        self.repo = repo
        self.clock = clock
        self.now = now
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="upload-worker", daemon=True)
        self._lock = threading.Lock()
        self._last_success_at: str | None = None
        self._last_error: str | None = None
        self._paused = False
        self._backoff = BACKOFF_MIN
        self.stopped_for_good = False

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    def wake(self) -> None:
        self._wake.set()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": True,
                "pending": self.repo.pending_upload_count(),
                "last_success_at": self._last_success_at,
                "last_error": self._last_error,
                "paused": self._paused,
            }

    # -- the loop ---------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                did_work = self.run_once()
            except Forbidden as exc:
                logger.error("jupiter refuses this camera's address (%s); uploads stopped until restart", exc)
                self._set_error("forbidden")
                self.stopped_for_good = True
                return
            except Retryable as exc:
                self._set_error(str(exc))
                logger.warning("upload paused: %s; retrying in %.0f s", exc, self._backoff)
                self._sleep(self._backoff)
                self._backoff = min(self._backoff * 2, BACKOFF_MAX)
                continue
            except Exception:  # noqa: BLE001 - the thread must outlive a surprise
                logger.exception("upload worker: unexpected error; retrying in %.0f s", self._backoff)
                self._sleep(self._backoff)
                self._backoff = min(self._backoff * 2, BACKOFF_MAX)
                continue
            self._backoff = BACKOFF_MIN
            if not did_work:
                self._sleep(IDLE_SECONDS)

    def _sleep(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _set_error(self, error: str | None) -> None:
        with self._lock:
            self._last_error = error

    def _mark(self, rid: str, result: str) -> None:
        self.repo.mark_uploaded(rid, result, self.now().isoformat(timespec="seconds"))

    def _wait_for_no_viewer(self) -> None:
        while self.viewer_count() > 0 and not self._stop.is_set():
            with self._lock:
                self._paused = True
            self._stop.wait(VIEWER_POLL_SECONDS)
        with self._lock:
            self._paused = False

    def run_once(self) -> bool:
        """One pass over the queue. True if there was anything to do.
        Raises Forbidden and Retryable for the loop to handle."""
        pending = self.repo.pending_uploads(CHECK_BATCH)
        if not pending:
            return False
        verdict = self.client.check([{"id": r["id"], "saved": bool(r["saved"])} for r in pending])
        by_id = {r["id"]: r for r in pending}
        for rid in verdict.get("have", []):
            self._mark(rid, "have")
        for rid in verdict.get("decline", []):
            self._mark(rid, "declined")
        wanted = [by_id[rid] for rid in verdict.get("want", []) if rid in by_id]
        wanted.sort(key=lambda r: r["timestamp"], reverse=True)
        for row in wanted:
            if self._stop.is_set():
                return True
            self._upload(row)
        return True

    def _upload(self, row: dict[str, Any]) -> None:
        rid = row["id"]
        clip_dir = self.recordings_dir / rid
        video = clip_dir / VIDEO_NAME
        if not video.is_file():
            logger.warning("%s: video.mp4 is gone before it was uploaded; marking rejected", rid)
            self._mark(rid, "rejected")
            return
        files = {VIDEO_NAME: video}
        thumb = clip_dir / THUMBNAIL_NAME
        if thumb.is_file():
            files[THUMBNAIL_NAME] = thumb
        saved = bool(row["saved"])
        for attempt in (1, 2):
            self._wait_for_no_viewer()
            if self._stop.is_set():
                return
            try:
                declared = self._send(rid, files, saved)
                stored_now = self.client.commit(
                    rid, {"timestamp": to_api(row["timestamp"]), "saved": saved, "files": declared}
                )
            except Aborted:
                logger.info("%s: a viewer appeared, upload will resume", rid)
                self._wait_for_no_viewer()
                continue
            except AlreadyStored:
                self._mark(rid, "have")
                return
            except Declined:
                self._mark(rid, "declined")
                return
            except Rejected as exc:
                if attempt == 1 and "SHA-256" in str(exc):
                    logger.warning("%s: hash mismatch, sending again", rid)
                    continue
                logger.warning("%s: jupiter rejected the clip (%s); marking rejected", rid, exc)
                self._mark(rid, "rejected")
                return
            self._mark(rid, "stored")
            with self._lock:
                self._last_success_at = self.now().isoformat(timespec="seconds")
                self._last_error = None
            logger.info("%s: %s on jupiter", rid, "stored" if stored_now else "already there")
            return
        logger.warning("%s: upload gave up after two attempts; left pending", rid)

    def _send(self, rid: str, files: dict[str, Path], saved: bool) -> dict[str, dict[str, Any]]:
        declared: dict[str, dict[str, Any]] = {}
        for name, path in files.items():
            digest = sha256_file(path)
            self.client.put_file(
                rid, name, path, digest, saved=saved, should_abort=lambda: self.viewer_count() > 0
            )
            declared[name] = {"sha256": digest, "size": path.stat().st_size}
        return declared
