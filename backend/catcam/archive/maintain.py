"""Keep one camera's part of the archive consistent, and say whether the
camera is still pushing.

Phase 4 removed the pull: clips arrive only through ingest
(catcam/server/ingest.py). What remains per camera is local housekeeping
and one GET:

- reconcile the clips directory with the index. A complete directory
  (it has meta.json) with no row means a kill landed between the rename
  and the index write: re-index it. An incomplete one is junk, and so is
  a tombstoned one that survived a kill between the tombstone and the
  delete. Staging older than an hour is an upload that will never commit.
- read the node's /status and record the camera as succeeding or failing,
  so the phase 1 alert fires when a camera stops archiving.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from catcam.archive.client import NodeClient
from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex
from catcam.archive.layout import INCOMING_SUFFIX, META_NAME, TMP_SUFFIX, STALE_INCOMING_SECONDS, index_row, is_valid_id
from catcam.recordings.storage import directory_size

logger = logging.getLogger(__name__)

#: A pushing Pi with clips waiting and no success for this long has stalled.
UPLOAD_STALL_SECONDS = 3600


@dataclass
class MaintainResult:
    camera_id: str
    reconciled: int = 0
    removed: int = 0
    pending: int | None = None  # the Pi's upload queue, when it reported one
    error: str | None = None


def _now_iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def upload_problem(status: dict[str, Any], now: datetime) -> str | None:
    """Why this /status says the camera isn't archiving, or None."""
    upload = status.get("upload")
    if not isinstance(upload, dict) or not upload.get("enabled"):
        return "upload is not enabled on the camera"
    if upload.get("last_error") == "forbidden":
        return "jupiter refused the camera's address (check upload_from)"
    pending = upload.get("pending")
    if isinstance(pending, int) and not isinstance(pending, bool) and pending > 0:
        last = upload.get("last_success_at")
        try:
            last_at = datetime.fromisoformat(last) if isinstance(last, str) else None
        except ValueError:
            last_at = None
        if last_at is not None and last_at.tzinfo is None:
            # No offset: the Pi's zone (New York) isn't jupiter's (UTC), so
            # its age can't be known. Don't call that a stall.
            return None
        if last_at is None or now - last_at > timedelta(seconds=UPLOAD_STALL_SECONDS):
            since = last if last_at is not None else "never"
            return f"{pending} clip(s) waiting to upload, last success {since}"
    return None


class CameraMaintain:
    def __init__(
        self,
        camera: dict[str, Any],
        client: NodeClient,
        index: ArchiveIndex,
        config: ArchiveConfig,
        *,
        now: datetime,
        clock: Any = time.time,
    ):
        self.camera_id = camera["id"]
        self.client = client
        self.index = index
        self.config = config
        self.now = now
        self.clock = clock
        self.camera_dir = config.clips_dir / self.camera_id
        self.result = MaintainResult(camera_id=self.camera_id)

    def run(self) -> MaintainResult:
        """Reconcile, then check the camera. Reconcile is local and runs even
        when the camera is off; the check records success or failure."""
        r = self.result
        try:
            self.reconcile()
        except Exception as exc:  # noqa: BLE001 - one camera's folders must not stop the rest
            logger.warning("%s: reconcile failed: %s", self.camera_id, exc)
        try:
            status = self.client.status()
            upload = status.get("upload")
            if isinstance(upload, dict) and isinstance(upload.get("pending"), int):
                r.pending = upload["pending"]
            r.error = upload_problem(status, self.now)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            r.error = f"camera unreachable: {type(exc).__name__}: {exc}"
        if r.error:
            self.index.record_failure(self.camera_id, r.error, _now_iso(self.now))
        else:
            self.index.record_success(self.camera_id, _now_iso(self.now))
        return r

    def reconcile(self) -> None:
        if not self.camera_dir.is_dir():
            return
        known = self.index.ids(self.camera_id)
        pruned = self.index.pruned_ids(self.camera_id)
        for entry in sorted(self.camera_dir.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name.endswith(TMP_SUFFIX):
                logger.info("%s: removing leftover %s", self.camera_id, entry.name)
                shutil.rmtree(entry)
                self.result.removed += 1
                continue
            if entry.name.endswith(INCOMING_SUFFIX):
                # An upload in progress is fresh; only a dead one is removed.
                if self.clock() - entry.stat().st_mtime > STALE_INCOMING_SECONDS:
                    logger.info("%s: removing abandoned upload %s", self.camera_id, entry.name)
                    shutil.rmtree(entry, ignore_errors=True)
                    self.result.removed += 1
                continue
            if not is_valid_id(entry.name) or entry.name in known:
                continue
            if entry.name in pruned:
                logger.info("%s: removing tombstoned leftover %s", self.camera_id, entry.name)
                shutil.rmtree(entry)
                self.result.removed += 1
                continue
            self._reindex(entry)

    def _reindex(self, entry: Path) -> None:
        meta_path = entry / META_NAME
        if not meta_path.is_file():
            logger.info("%s: removing incomplete clip %s", self.camera_id, entry.name)
            shutil.rmtree(entry)
            self.result.removed += 1
            return
        try:
            meta = json.loads(meta_path.read_text())
            if meta.get("id") != entry.name:
                raise ValueError(f"meta.json names {meta.get('id')!r}")
            row = index_row(
                self.camera_id,
                meta,
                size=directory_size(entry),
                archived_at=meta.get("archived_at") or _now_iso(self.now),
                seen_at=meta.get("archived_at") or _now_iso(self.now),
            )
        except (ValueError, KeyError, TypeError) as exc:
            logger.warning("%s: %s has an unreadable meta.json (%s), removing", self.camera_id, entry.name, exc)
            shutil.rmtree(entry)
            self.result.removed += 1
            return
        # Through the same statement ingest uses: a delete that lands while
        # this runs wins, and a commit that got here first keeps its row.
        if self.index.insert_unless_pruned(row):
            self.result.reconciled += 1
            logger.info("%s: re-indexed %s from meta.json", self.camera_id, entry.name)
        elif self.index.is_pruned(self.camera_id, entry.name):
            logger.info("%s: %s was deleted meanwhile, removing it", self.camera_id, entry.name)
            shutil.rmtree(entry, ignore_errors=True)
            self.result.removed += 1


def maintain_camera(
    camera: dict[str, Any],
    client: NodeClient,
    index: ArchiveIndex,
    config: ArchiveConfig,
    *,
    now: datetime,
    **kwargs: Any,
) -> MaintainResult:
    return CameraMaintain(camera, client, index, config, now=now, **kwargs).run()
