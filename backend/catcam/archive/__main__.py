"""python -m catcam.archive: the archive's command line.

    maintain [--camera ID]                       reconcile, check each camera, prune
    analyze [--camera ID] [--limit N] ...        detection over stored clips
    stats                                        what the archive holds
    token CAMERA_ID                              a new upload token for a camera

Exit codes: 0 on success (including a run that skipped a locked archive or
an offline camera), 2 on a bad config, 1 on an unexpected failure.
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from catcam.archive import alerts, analyze, notify, retention
from catcam.archive.client import NodeClient, make_http_client
from catcam.archive.config import ArchiveConfig, ArchiveConfigError, data_dir, load_archive_config
from catcam.archive.index import ArchiveIndex
from catcam.archive.maintain import maintain_camera

logger = logging.getLogger("catcam.archive")

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_CONFIG = 2

#: A cat found in a clip older than this is recorded but not announced: after
#: an outage the backlog drains, and "Cat on Venus at 03:12" at noon is noise.
NOTIFY_MAX_AGE_SECONDS = 3600


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # One line per request is noise; failures come through as warnings.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m catcam.archive", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("maintain", help="reconcile clips, check each camera is pushing, then prune")
    run.add_argument("--camera", metavar="ID", help="only this camera")

    sub.add_parser("stats", help="clips, bytes and camera state per camera")

    tok = sub.add_parser("token", help="print a new upload token for a camera and the hash for config.json")
    tok.add_argument("camera_id")

    an = sub.add_parser("analyze", help="run detection over stored clips")
    an.add_argument("--camera", metavar="ID", help="only this camera")
    an.add_argument("--since", metavar="YYYY-MM-DD", help="only clips recorded on or after this day")
    an.add_argument("--force", action="store_true", help="re-analyze clips that already have detections")
    an.add_argument("--compare", action="store_true",
                    help="re-run detection on node-analyzed clips without writing; report has_cat agreement")
    an.add_argument("--limit", type=int, metavar="N", help="at most N clips (default for pending: analysis_batch)")
    return parser.parse_args(argv)


class _Lock:
    """An exclusive flock on the archive, released on exit. maintain prunes
    clips and analyze writes into them; they must not overlap."""

    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.handle.close()
            self.handle = None
            return False
        return True

    def release(self) -> None:
        if self.handle is not None:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone()


def _select_cameras(cameras: list[dict[str, Any]], camera_id: str | None) -> list[dict[str, Any]] | None:
    if not camera_id:
        return cameras
    chosen = [c for c in cameras if c["id"] == camera_id]
    if not chosen:
        logger.error("no camera with id %r in config.json", camera_id)
        return None
    return chosen


def cmd_maintain(
    args: argparse.Namespace,
    config: ArchiveConfig,
    cameras: list[dict[str, Any]],
    *,
    now: datetime,
    http_for: Callable[[dict[str, Any]], httpx.Client],
    ntfy: httpx.Client,
    disk_free: Callable[[Path], int],
) -> int:
    selected = _select_cameras(cameras, args.camera)
    if selected is None:
        return EXIT_FAILURE
    if not selected:
        logger.warning("no cameras configured")

    lock = _Lock(config.lock_path)
    if not lock.acquire():
        logger.info("another run holds %s; leaving it to finish", config.lock_path)
        return EXIT_OK
    try:
        with ArchiveIndex(config.db_path) as index:
            for camera in selected:
                with http_for(camera) as http:
                    result = maintain_camera(camera, NodeClient(camera["url"], http), index, config, now=now)
                pending = "" if result.pending is None else f", {result.pending} waiting to upload"
                logger.info(
                    "%s: %s. reconciled %d, removed %d%s%s",
                    camera["id"], "error" if result.error else "ok", result.reconciled, result.removed,
                    pending, f": {result.error}" if result.error else "",
                )
            freed = retention.enforce(index, config, now=now, disk_free=disk_free)
            logger.info("retention freed %d MB", freed // 1_048_576)
            alerts.camera_alerts(
                index, topic=config.ntfy_topic, after_hours=config.alert_after_hours, now=now, http=ntfy,
                camera_ids={c["id"] for c in cameras},
            )
    finally:
        lock.release()
    return EXIT_OK


def detector_factory(config: ArchiveConfig) -> Any | None:
    """The real detector, or None (logged) when the model file is absent.
    Tests replace this through main(detector_factory=...)."""
    if not analyze.inference_available(config):
        logger.warning("no model at %s; clips will stay unanalyzed", config.model_path)
        return None
    return analyze.build_detector(config)


def cmd_analyze(
    args: argparse.Namespace,
    config: ArchiveConfig,
    cameras: list[dict[str, Any]],
    *,
    now: datetime,
    ntfy: httpx.Client,
) -> int:
    # The same lock as maintain: both write the index, and retention may
    # prune a clip this is analyzing. --compare only reads clips, but takes
    # it too so a prune can't pull a video out from under it.
    lock = _Lock(config.lock_path)
    if not lock.acquire():
        logger.info("another run holds %s; try again later", config.lock_path)
        return EXIT_OK
    try:
        return _cmd_analyze_locked(args, config, cameras, now=now, ntfy=ntfy)
    finally:
        lock.release()


def _cmd_analyze_locked(
    args: argparse.Namespace,
    config: ArchiveConfig,
    cameras: list[dict[str, Any]],
    *,
    now: datetime,
    ntfy: httpx.Client,
) -> int:
    since_ts = None
    if args.since:
        try:
            since_ts = int(datetime.fromisoformat(args.since).astimezone().timestamp())
        except ValueError:
            logger.error("--since must be YYYY-MM-DD")
            return EXIT_FAILURE
    pending_only = not (args.compare or args.force)
    with ArchiveIndex(config.db_path) as index:
        analyze.migrate_json(config.clips_dir, index)
        if args.compare:
            sql = "SELECT camera_id, id, ts, has_cat FROM recordings WHERE analyzed = 1 AND analyzed_by = 'node'"
        elif args.force:
            sql = "SELECT camera_id, id, ts, has_cat FROM recordings WHERE 1 = 1"
        else:
            sql = "SELECT camera_id, id, ts, has_cat FROM recordings WHERE analyzed = 0"
        params: list[Any] = []
        if args.camera:
            sql += " AND camera_id = ?"
            params.append(args.camera)
        if since_ts is not None:
            sql += " AND ts >= ?"
            params.append(since_ts)
        sql += " ORDER BY ts, camera_id, id"
        # Pending runs every minute from a timer: a bounded batch leaves
        # maintain a turn at the lock while a backlog drains.
        limit = args.limit or (config.analysis_batch if pending_only else None)
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        rows = [dict(r) for r in index.conn.execute(sql, params)]
        if not rows:
            logger.info("nothing to analyze")
            return EXIT_OK

        # Only now, with work to do: loading the model costs a second of CPU,
        # and a missing model is a known state, not a failed run every minute.
        detector = _DETECTOR_FACTORY(config)
        if detector is None:
            return EXIT_OK if pending_only else EXIT_FAILURE
        logger.info("%s %d clip(s)", "comparing" if args.compare else "analyzing", len(rows))

        if args.compare:
            # Detection only, no writes: count has_cat agreement per camera.
            agree: dict[str, list[int]] = {}
            for row in rows:
                clip_dir = config.clips_dir / row["camera_id"] / row["id"]
                found = _detect_has_cat(clip_dir, detector)
                if found is None:
                    continue
                tally = agree.setdefault(row["camera_id"], [0, 0])
                tally[0 if found == bool(row["has_cat"]) else 1] += 1
            for cam, (same, diff) in sorted(agree.items()):
                total = same + diff
                print(f"{cam:<12} agree {same:>5}  disagree {diff:>5}  ({100 * same / total:.1f}% of {total})")
            return EXIT_OK

        done = 0
        cats: dict[str, list[str]] = {}
        fresh_ts = int(now.timestamp()) - NOTIFY_MAX_AGE_SECONDS
        for row in rows:
            clip_dir = config.clips_dir / row["camera_id"] / row["id"]
            if not (clip_dir / "video.mp4").is_file():
                continue
            try:
                outcome = analyze.analyze_clip(
                    clip_dir, row["camera_id"], row["id"], index=index, detector=detector, now=now
                )
            except Exception as exc:  # noqa: BLE001 - one clip, logged, retried next run
                logger.warning("%s/%s: analysis raised, leaving it for the next run: %s", row["camera_id"], row["id"], exc)
                continue
            done += 1
            if pending_only and getattr(outcome, "has_cat", False) and row["ts"] >= fresh_ts:
                cats.setdefault(row["camera_id"], []).append(row["id"])
        logger.info("analyzed %d clip(s)", done)
        by_id = {c["id"]: c for c in cameras}
        for camera_id, ids in cats.items():
            notify.cat_detected(config, index, by_id.get(camera_id, {"id": camera_id}), ids, now=now, http=ntfy)
    return EXIT_OK


def _detect_has_cat(clip_dir: Path, detector: Any) -> bool | None:
    """Detection over a clip's sampled frames without touching the archive.
    None if the clip can't be decoded."""
    import cv2

    cap = cv2.VideoCapture(str(clip_dir / "video.mp4"))
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) if cap.isOpened() else 0
        if total <= 0:
            return None
        for idx in analyze._sample_indices(total):
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, bgr = cap.read()
            if not ok:
                continue
            ok, buf = cv2.imencode(".jpg", bgr)
            if ok and any(d.class_name == "cat" for d in detector.detect(bytes(buf))):
                return True
        return False
    finally:
        cap.release()


_DETECTOR_FACTORY: Callable[[ArchiveConfig], Any | None] = detector_factory


def cmd_token(args: argparse.Namespace, cameras: list[dict[str, Any]]) -> int:
    """Print a fresh token for the Pi and the line for jupiter's config.
    Writes nothing: the operator puts each half where it belongs."""
    from catcam.archive.tokens import hash_token, new_token

    if args.camera_id not in {c["id"] for c in cameras}:
        logger.error("no camera with id %r in config.json", args.camera_id)
        return EXIT_FAILURE
    token = new_token()
    print(f"Token for {args.camera_id}'s config.json \"upload\" block (shown once):\n  {token}")
    print(f"Line for this camera's entry in jupiter's config.json:\n  \"upload_token_sha256\": \"{hash_token(token)}\"")
    return EXIT_OK


def cmd_stats(config: ArchiveConfig, *, disk_free: Callable[[Path], int]) -> int:
    with ArchiveIndex(config.db_path) as index:
        rows = index.stats()
        total = index.total_bytes()
    print(f"{'camera':<12} {'clips':>6} {'saved':>6} {'GB':>7}  {'oldest':<25} {'newest':<25} last check")
    for row in rows:
        last = row["last_success_at"] or "never"
        if row["last_error"]:
            last += f"  ERROR {row['last_error']}"
        print(
            f"{row['camera_id']:<12} {row['count']:>6} {row['saved'] or 0:>6} "
            f"{(row['bytes'] or 0) / 1e9:>7.2f}  {row['oldest'] or '-':<25} {row['newest'] or '-':<25} {last}"
        )
    free = disk_free(config.clips_dir) if config.clips_dir.exists() else disk_free(config.data_dir)
    print(
        f"\ntotal {total / 1e9:.2f} GB of {config.max_bytes / 1e9:.0f} GB cap; "
        f"{free / 1e9:.1f} GB free on {config.clips_dir} (floor {config.min_free_bytes / 1e9:.0f} GB)"
    )
    return EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    now: datetime | None = None,
    http_for: Callable[[dict[str, Any]], httpx.Client] | None = None,
    ntfy: httpx.Client | None = None,
    disk_free: Callable[[Path], int] | None = None,
    detector_factory: Callable[[ArchiveConfig], Any | None] | None = None,
) -> int:
    """Entry point. The keyword arguments exist for tests."""
    _configure_logging()
    args = _parse_args(argv)
    now = now or _now()
    http_for = http_for or (lambda camera: make_http_client())
    ntfy = ntfy or httpx.Client()
    disk_free = disk_free or (lambda p: shutil.disk_usage(p).free)
    global _DETECTOR_FACTORY
    _DETECTOR_FACTORY = detector_factory or globals()["detector_factory"]

    try:
        config, cameras = load_archive_config()
    except ArchiveConfigError as exc:
        logger.error("%s", exc)
        alerts.run_alert(
            data_dir() / "alert-state.json",
            cause="config",
            topic=os.environ.get("NTFY_TOPIC", ""),
            message=f"The archive can't run: {exc}",
            now=now,
            http=ntfy,
        )
        return EXIT_CONFIG

    try:
        if args.command == "maintain":
            return cmd_maintain(args, config, cameras, now=now, http_for=http_for, ntfy=ntfy, disk_free=disk_free)
        if args.command == "stats":
            return cmd_stats(config, disk_free=disk_free)
        if args.command == "token":
            return cmd_token(args, cameras)
        if args.command == "analyze":
            return cmd_analyze(args, config, cameras, now=now, ntfy=ntfy)
        return EXIT_FAILURE
    except Exception as exc:  # noqa: BLE001 - the timer needs a non-zero exit, not a traceback alone
        logger.exception("%s failed", args.command)
        alerts.run_alert(
            config.alert_state_path,
            cause="crash",
            topic=config.ntfy_topic,
            message=f"The archive {args.command} crashed: {type(exc).__name__}: {exc}",
            now=now,
            http=ntfy,
        )
        return EXIT_FAILURE


if __name__ == "__main__":
    sys.exit(main())
