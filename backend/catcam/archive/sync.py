"""Copy one camera node's recent and saved clips into the archive.

Per camera, a run reconciles the clips directory with the index, reads the
node's listing (newest first, only as far back as the window plus the
saved clips), refreshes flags and late analysis on clips it already holds,
and copies what's new. It only ever GETs from the node.

Each clip is built in <id>.tmp/ and renamed into place when complete, then
indexed, so a reader never sees a half-copied clip. meta.json is written
last and marks a complete directory: reconcile re-indexes any complete
directory the index doesn't know (a kill between rename and index write)
and deletes any without one.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from catcam.archive.client import NodeClient, ShortDownload
from catcam.archive.config import ArchiveConfig
from catcam.archive.index import ArchiveIndex, epoch
from catcam.recordings.storage import directory_size, safe_recording_dir

logger = logging.getLogger(__name__)

META_NAME = "meta.json"
THUMBNAIL_NAME = "thumbnail_sm.jpg"
DETECTIONS_NAME = "detections.json"
TMP_SUFFIX = ".tmp"

#: How often sync re-asks the node whether someone is watching.
STATUS_RECHECK_SECONDS = 15.0

#: Frame files are named by the analyzer as a five-digit frame index. Anything
#: else from a node's detections payload is refused before it becomes a path.
FRAME_NAME = re.compile(r"^\d{5}\.jpg$")


class DiskLow(Exception):
    """Free space on the clips disk fell below the configured floor."""


class ViewerPresent(Exception):
    """The node has a live viewer; downloads must stop for this run."""


class BadClip(Exception):
    """One clip's data from the node is unusable; skip it, keep going."""


@dataclass
class SyncResult:
    camera_id: str
    copied: int = 0
    skipped: int = 0
    refreshed: int = 0
    reconciled: int = 0
    bytes: int = 0
    paused: bool = False
    held: int = 0  # clips the archive already had for this camera at the start
    analyzed: int = 0  # clips jupiter ran detection on this run
    analysis_errors: int = 0  # clips whose analysis raised (left for the next run)
    cats: list[str] = field(default_factory=list)  # ids of clips found to have a cat
    copied_ids: list[str] = field(default_factory=list)  # this run's copies, analyzed first
    disk_low: bool = False
    error: str | None = None
    planned: list[dict[str, Any]] = field(default_factory=list)


def _now_iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _is_valid_id(rid: str) -> bool:
    """Recording ids are YYYY-MM-DD_HH-MM-SS; anything else is refused before
    it becomes a path component."""
    if len(rid) != 19 or rid[10] != "_":
        return False
    try:
        datetime.strptime(rid, "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return False
    return True


def _atomic_write_json(path: Path, payload: Any) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(payload, indent=2, sort_keys=True))
    os.replace(part, path)


def _viewer_count(status: dict[str, Any]) -> int:
    value = status.get("viewer_count", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _meta(camera_id: str, row: dict[str, Any], archived_at: str) -> dict[str, Any]:
    return {**row, "camera_id": camera_id, "archived_at": archived_at}


def _index_row(camera_id: str, row: dict[str, Any], *, size: int, archived_at: str, seen_at: str) -> dict[str, Any]:
    return {
        "camera_id": camera_id,
        "id": row["id"],
        "ts": epoch(row["timestamp"]),
        "timestamp": row["timestamp"],
        "size": size,
        "analyzed": bool(row.get("analyzed")),
        "has_cat": bool(row.get("has_cat")),
        "has_human": bool(row.get("has_human")),
        "saved": bool(row.get("saved")),
        "archived_at": archived_at,
        "last_seen_at": seen_at,
        # Present in a meta.json jupiter's analyzer wrote; absent from a
        # node's listing row. Reconcile must not lose who analyzed a clip.
        "analyzed_at": row.get("analyzed_at"),
        "analyzed_by": row.get("analyzed_by"),
    }


class CameraSync:
    def __init__(
        self,
        camera: dict[str, Any],
        client: NodeClient,
        index: ArchiveIndex,
        config: ArchiveConfig,
        *,
        now: datetime,
        clock: Callable[[], float] = time.monotonic,
        disk_free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
        dry_run: bool = False,
        limit: int | None = None,
        analyzer: Callable[[Path, str, str], Any] | None = None,
    ):
        self.camera_id = camera["id"]
        self.client = client
        self.index = index
        self.config = config
        self.now = now
        self.clock = clock
        self.disk_free = disk_free
        self.dry_run = dry_run
        self.limit = limit
        # Phase 3: called as analyzer(clip_dir, camera_id, rid) for each
        # clip that needs detection, after the copies. None means the node
        # still analyzes, or there is no model: clips stay analyzed = 0.
        self.analyzer = analyzer
        self.camera_dir = config.clips_dir / self.camera_id
        self.result = SyncResult(camera_id=self.camera_id)
        self._last_status_at: float | None = None
        self.window_ts = int((now - timedelta(days=config.max_age_days)).timestamp())

    # -- entry point ------------------------------------------------------

    def run(self) -> SyncResult:
        """Sync this camera. A pause records nothing (the camera is fine,
        we just didn't download); everything else records a success or a
        failure, so the alert for a camera that hasn't synced can fire."""
        r = self.result
        try:
            if not self.dry_run:
                self.reconcile()
            status = self._status()
            if _viewer_count(status) > 0:
                logger.info("%s: a viewer is watching, skipping downloads this run", self.camera_id)
                r.paused = True
            listed = self._listing()
            # Reported on every path, a pause included, so the summary never
            # reads as if a paused camera's archive had emptied.
            r.held = len(self.index.ids(self.camera_id) & listed.keys())
            self._refresh_flags(listed)
            if not r.paused:
                self._refresh_analysis(listed)
                self._copy_new(listed)
        except ViewerPresent:
            r.paused = True
        except DiskLow as exc:
            r.disk_low = True
            r.error = str(exc)
            logger.warning("%s: %s", self.camera_id, exc)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as exc:  # noqa: BLE001 - one camera's trouble must not stop the others
            r.error = f"{type(exc).__name__}: {exc}"
            logger.warning("%s: sync failed: %s", self.camera_id, r.error, exc_info=not isinstance(exc, (httpx.HTTPError, ShortDownload, OSError)))
        # Detection needs nothing from the Pi, so it runs on every path: a
        # viewer pause, an offline node, a disk-low stop. It is jupiter's own
        # work, so its failures are logged and counted here and never become
        # this camera's sync failure (which would alert about a Pi that is
        # fine) and never escape (which would abandon the other cameras).
        try:
            self._analyze_pending()
        except Exception:  # noqa: BLE001
            logger.exception("%s: analysis batch failed", self.camera_id)
            r.analysis_errors += 1
        if self.dry_run or r.paused:
            return r
        if r.error:
            self.index.record_failure(self.camera_id, r.error, _now_iso(self.now))
        else:
            self.index.record_success(self.camera_id, _now_iso(self.now))
        return r

    # -- steps ------------------------------------------------------------

    def reconcile(self) -> None:
        """Make the clips directory and the index agree before copying.

        Leftover .tmp/ directories are half-copied clips: delete them. A
        complete directory (it has meta.json) with no row means a kill landed
        between the rename and the index write: re-index it. An incomplete
        directory with no row is junk: delete it. A directory whose clip is
        tombstoned survived a kill between the tombstone and the delete:
        delete it.
        """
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
                continue
            if not _is_valid_id(entry.name) or entry.name in known:
                continue
            if entry.name in pruned:
                logger.info("%s: removing tombstoned leftover %s", self.camera_id, entry.name)
                shutil.rmtree(entry)
                continue
            meta_path = entry / META_NAME
            if not meta_path.is_file():
                logger.info("%s: removing incomplete clip %s", self.camera_id, entry.name)
                shutil.rmtree(entry)
                continue
            try:
                meta = json.loads(meta_path.read_text())
                if meta.get("id") != entry.name:
                    raise ValueError(f"meta.json names {meta.get('id')!r}")
                row = _index_row(
                    self.camera_id,
                    meta,
                    size=directory_size(entry),
                    archived_at=meta.get("archived_at") or _now_iso(self.now),
                    seen_at=meta.get("archived_at") or _now_iso(self.now),
                )
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("%s: %s has an unreadable meta.json (%s), removing", self.camera_id, entry.name, exc)
                shutil.rmtree(entry)
                continue
            self.index.upsert(row)
            self.result.reconciled += 1
            logger.info("%s: re-indexed %s from meta.json", self.camera_id, entry.name)

    def _status(self) -> dict[str, Any]:
        status = self.client.status()
        self._last_status_at = self.clock()
        return status

    def _check_viewer(self) -> None:
        if self._last_status_at is not None and self.clock() - self._last_status_at < STATUS_RECHECK_SECONDS:
            return
        if _viewer_count(self._status()) > 0:
            logger.info("%s: a viewer appeared, stopping downloads this run", self.camera_id)
            raise ViewerPresent()

    def _listing(self) -> dict[str, dict[str, Any]]:
        """Rows the archive cares about: the window, newest first, plus saved.

        Stops paging once a row falls outside the window. The listing is
        newest first and the window is a suffix of the node's history, so
        nothing past the first out-of-window row can be inside it.
        """
        rows: dict[str, dict[str, Any]] = {}
        for row in self.client.iter_recordings(self.config.page_size):
            ts = self._row_ts(row)
            if ts is None:
                continue
            if ts < self.window_ts:
                break
            rows[row["id"]] = row
        for row in self.client.iter_recordings(self.config.page_size, saved=True):
            if self._row_ts(row) is not None:
                rows.setdefault(row["id"], row)
        return rows

    def _row_ts(self, row: Any) -> int | None:
        """The row's epoch, or None (logged) if the row is unusable."""
        if not isinstance(row, dict) or not _is_valid_id(str(row.get("id", ""))):
            logger.warning("%s: ignoring recording with odd id %r", self.camera_id, getattr(row, "get", lambda k, d=None: d)("id"))
            return None
        try:
            return epoch(row["timestamp"])
        except (KeyError, TypeError, ValueError):
            logger.warning("%s: ignoring recording %s with bad timestamp %r", self.camera_id, row["id"], row.get("timestamp"))
            return None

    def _refresh_flags(self, listed: dict[str, dict[str, Any]]) -> None:
        """Mirror the node's saved flag onto clips the archive already holds.
        A clip the node no longer lists keeps its last known flags.

        `analyzed` (and the cat/human flags that come with analysis) are not
        mirrored here: the index's analyzed=1 means "this directory holds
        the detections", and only _refresh_analysis may say so. Mirroring it
        would hide a clip whose detections still need fetching from every
        later run."""
        if self.dry_run:
            return
        seen_at = _now_iso(self.now)
        known = self.index.ids(self.camera_id)
        for rid in known & listed.keys():
            self.index.update_flags(
                self.camera_id, rid, saved=bool(listed[rid].get("saved")), last_seen_at=seen_at
            )

    def _analyze_pending(self) -> None:
        """Run detection on this camera's clips that have none yet, oldest
        first, bounded per run so a backlog never crowds out copying."""
        if self.analyzer is None or self.dry_run:
            return
        # This run's copies first, so a fresh cat is noticed now and not
        # after a backlog drains; then the backlog, oldest first, bounded.
        pending = {r["id"]: r for r in self.index.unanalyzed(self.camera_id)}
        order = [rid for rid in self.result.copied_ids if rid in pending]
        order += [rid for rid in pending if rid not in self.result.copied_ids][: self.config.analysis_batch]
        for rid in order:
            clip_dir = safe_recording_dir(self.camera_dir, rid)
            if clip_dir is None or not (clip_dir / "video.mp4").is_file():
                continue
            try:
                outcome = self.analyzer(clip_dir, self.camera_id, rid)
            except Exception as exc:  # noqa: BLE001 - one clip, logged, retried next run
                logger.warning("%s/%s: analysis raised, leaving it for the next run: %s", self.camera_id, rid, exc)
                self.result.analysis_errors += 1
                continue
            self.result.analyzed += 1
            if getattr(outcome, "has_cat", False):
                self.result.cats.append(rid)

    def _refresh_analysis(self, listed: dict[str, dict[str, Any]]) -> None:
        """Fetch detections, frames and the promoted thumbnail for clips that
        were copied before the node had analyzed them. Skipped once jupiter
        has analyzed a clip itself: its result stands."""
        for stored in self.index.unanalyzed(self.camera_id):
            row = listed.get(stored["id"])
            if row is None or not row.get("analyzed"):
                continue
            if stored.get("analyzed_by") == "jupiter":
                continue
            if self.dry_run:
                self.result.planned.append({"action": "refresh", "id": stored["id"]})
                self.result.refreshed += 1
                continue
            self._check_viewer()
            clip_dir = safe_recording_dir(self.camera_dir, stored["id"])
            if clip_dir is None or not clip_dir.is_dir():
                continue
            try:
                self._fetch_analysis(stored["id"], clip_dir)
            except BadClip as exc:
                logger.warning("%s: not refreshing %s: %s", self.camera_id, stored["id"], exc)
                self.result.skipped += 1
                continue
            self._fetch_thumbnail(stored["id"], clip_dir)
            _atomic_write_json(clip_dir / META_NAME, _meta(self.camera_id, row, stored["archived_at"]))
            self.index.upsert(
                _index_row(
                    self.camera_id,
                    row,
                    size=directory_size(clip_dir),
                    archived_at=stored["archived_at"],
                    seen_at=_now_iso(self.now),
                )
            )
            self.result.refreshed += 1
            logger.info("%s: refreshed analysis for %s", self.camera_id, stored["id"])

    def _copy_new(self, listed: dict[str, dict[str, Any]]) -> None:
        known = self.index.ids(self.camera_id)
        pruned = self.index.pruned_ids(self.camera_id)
        grace_ts = int((self.now - timedelta(seconds=self.config.analysis_grace_seconds)).timestamp())
        candidates = sorted(
            (row for rid, row in listed.items() if rid not in known),
            key=lambda row: epoch(row["timestamp"]),  # validated by _listing
            reverse=True,
        )
        for row in candidates:
            rid = row["id"]
            ts = epoch(row["timestamp"])
            if rid in pruned and not row.get("saved"):
                self.result.skipped += 1
                continue
            if ts < self.window_ts and not row.get("saved"):
                self.result.skipped += 1
                continue
            if not row.get("analyzed") and ts > grace_ts:
                self.result.skipped += 1
                continue
            if self.limit is not None and self.result.copied >= self.limit:
                break
            if self.dry_run:
                self.result.planned.append({"action": "copy", "id": rid, "size": row.get("size", 0)})
                self.result.copied += 1
                self.result.bytes += int(row.get("size", 0))
                continue
            self._check_viewer()
            self._check_disk()
            try:
                copied = self._copy_clip(row)
            except BadClip as exc:
                logger.warning("%s: skipping %s: %s", self.camera_id, rid, exc)
                self.result.skipped += 1
                continue
            if copied is None:
                self.result.skipped += 1
                continue
            self.result.copied += 1
            self.result.bytes += copied
            if not row.get("analyzed"):
                self.result.copied_ids.append(rid)

    # -- one clip ---------------------------------------------------------

    def _check_disk(self) -> None:
        self.config.clips_dir.mkdir(parents=True, exist_ok=True)
        free = self.disk_free(self.config.clips_dir)
        if free < self.config.min_free_bytes:
            raise DiskLow(f"{free // 1_048_576} MB free on {self.config.clips_dir}, floor is {self.config.min_free_bytes // 1_048_576} MB")

    def _copy_clip(self, row: dict[str, Any]) -> int | None:
        """Copy one clip. None if the node deleted it meanwhile."""
        rid = row["id"]
        final_dir = safe_recording_dir(self.camera_dir, rid)
        if final_dir is None:
            logger.warning("%s: refusing path for id %r", self.camera_id, rid)
            return None
        tmp_dir = final_dir.with_name(rid + TMP_SUFFIX)
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        tmp_dir.mkdir(parents=True)
        try:
            if self.client.download(f"/recordings/{rid}", tmp_dir / "video.mp4") is None:
                logger.info("%s: %s was deleted on the node before it could be copied", self.camera_id, rid)
                shutil.rmtree(tmp_dir)
                return None
            self._fetch_thumbnail(rid, tmp_dir)
            if row.get("analyzed"):
                self._fetch_analysis(rid, tmp_dir)
            archived_at = _now_iso(self.now)
            _atomic_write_json(tmp_dir / META_NAME, _meta(self.camera_id, row, archived_at))
            if final_dir.exists():
                shutil.rmtree(final_dir)
            os.replace(tmp_dir, final_dir)
        except BaseException:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise
        size = directory_size(final_dir)
        self.index.upsert(_index_row(self.camera_id, row, size=size, archived_at=archived_at, seen_at=archived_at))
        logger.info("%s: copied %s (%d KB)", self.camera_id, rid, size // 1024)
        return size

    def _fetch_thumbnail(self, rid: str, clip_dir: Path) -> None:
        # A 404 is fine: a clip recorded before thumbnails existed has none.
        self.client.download(f"/recordings/{rid}/thumbnail", clip_dir / THUMBNAIL_NAME)

    def _fetch_analysis(self, rid: str, clip_dir: Path) -> None:
        payload = self.client.detections(rid)
        if payload is None:
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("frames", []), list):
            raise BadClip("detections payload is not shaped as expected")
        frames_dir = clip_dir / "frames"
        for frame in payload.get("frames", []):
            name = frame.get("thumbnail") if isinstance(frame, dict) else None
            if not isinstance(name, str) or not FRAME_NAME.match(name):
                raise BadClip(f"frame name {name!r} is not NNNNN.jpg")
            self.client.download(f"/recordings/{rid}/frames/{name}", frames_dir / name)
        _atomic_write_json(clip_dir / DETECTIONS_NAME, payload)


def sync_camera(
    camera: dict[str, Any],
    client: NodeClient,
    index: ArchiveIndex,
    config: ArchiveConfig,
    *,
    now: datetime | None = None,
    **kwargs: Any,
) -> SyncResult:
    now = now or datetime.now(timezone.utc).astimezone()
    return CameraSync(camera, client, index, config, now=now, **kwargs).run()
