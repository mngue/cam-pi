"""python -m catcam.archive: the archive's command line.

    sync [--camera ID] [--limit N] [--dry-run]   copy from every node, then prune
    stats                                        what the archive holds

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
from catcam.archive.sync import sync_camera

logger = logging.getLogger("catcam.archive")

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_CONFIG = 2


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # One line per GET is most of a run's output and none of its signal; the
    # archive logs what it copied, and failures come through as warnings.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m catcam.archive", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("sync", help="copy new clips from every camera node, then prune")
    run.add_argument("--camera", metavar="ID", help="only this camera")
    run.add_argument("--limit", type=int, metavar="N", help="copy at most N clips per camera")
    run.add_argument("--dry-run", action="store_true", help="report what would change; touch nothing")
    run.add_argument("--verbose", action="store_true", help="with --dry-run: list every clip, not just the first few")

    sub.add_parser("stats", help="clips, bytes and sync state per camera")

    an = sub.add_parser("analyze", help="run detection over stored clips")
    an.add_argument("--camera", metavar="ID", help="only this camera")
    an.add_argument("--since", metavar="YYYY-MM-DD", help="only clips recorded on or after this day")
    an.add_argument("--force", action="store_true", help="re-analyze clips that already have detections")
    an.add_argument("--compare", action="store_true",
                    help="re-run detection on node-analyzed clips without writing; report has_cat agreement")
    an.add_argument("--limit", type=int, metavar="N", help="at most N clips")
    return parser.parse_args(argv)


class _Lock:
    """An exclusive flock on the archive, released on exit. A second sync
    beside a timer run would delete the other's .tmp/ clip in progress."""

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


def cmd_sync(
    args: argparse.Namespace,
    config: ArchiveConfig,
    cameras: list[dict[str, Any]],
    *,
    now: datetime,
    http_for: Callable[[dict[str, Any]], httpx.Client],
    ntfy: httpx.Client,
    disk_free: Callable[[Path], int],
) -> int:
    if args.camera:
        cameras = [c for c in cameras if c["id"] == args.camera]
        if not cameras:
            logger.error("no camera with id %r in config.json", args.camera)
            return EXIT_FAILURE
    if not cameras:
        logger.warning("no cameras configured; nothing to sync")

    lock = _Lock(config.lock_path)
    if not args.dry_run and not lock.acquire():
        logger.info("another sync holds %s; leaving it to finish", config.lock_path)
        return EXIT_OK
    db_path = config.db_path
    if args.dry_run and not db_path.exists():
        # A dry run must touch nothing, and opening the index would create it:
        # report against an empty in-memory one instead.
        logger.info("no archive.db yet; reporting against an empty archive")
        db_path = Path(":memory:")
    try:
        with ArchiveIndex(db_path) as index:
            totals = {"copied": 0, "skipped": 0, "refreshed": 0, "bytes": 0, "analyzed": 0}
            retention_ran = False
            analyzer = None
            if not args.dry_run:
                # The first run after the v3 schema fills the detection
                # tables from the copied detections.json files.
                analyze.migrate_json(config.clips_dir, index)
                # A model that won't load (a half-downloaded file, an
                # incompatible onnxruntime) must not hold the copy job
                # hostage: copy without detection and say why.
                try:
                    detector = _DETECTOR_FACTORY(config)
                except Exception as exc:  # noqa: BLE001
                    logger.error("detector failed to load, copying without detection: %s", exc)
                    detector = None
                if detector is not None:
                    analyzer = lambda clip_dir, cam, rid: analyze.analyze_clip(  # noqa: E731
                        clip_dir, cam, rid, index=index, detector=detector, now=now
                    )
            for camera in cameras:
                with http_for(camera) as http:
                    client = NodeClient(camera["url"], http)
                    result = sync_camera(
                        camera, client, index, config,
                        now=now, dry_run=args.dry_run, limit=args.limit, disk_free=disk_free,
                        analyzer=analyzer,
                    )
                if result.cats:
                    notify.cat_detected(config, index, camera, result.cats, now=now, http=ntfy)
                for key in totals:
                    totals[key] += getattr(result, key)
                verb = "would copy" if args.dry_run else "copied"
                if result.paused:
                    state = "PAUSED, a viewer is watching; will continue next run"
                elif result.error:
                    state = "error"
                else:
                    state = "ok"
                logger.info(
                    "%s: %s. %s %d (%d MB), already held %d, refreshed %d, analyzed %d%s, skipped %d, reconciled %d%s",
                    camera["id"], state, verb, result.copied, result.bytes // 1_048_576, result.held,
                    result.refreshed, result.analyzed,
                    f" ({result.analysis_errors} failed, retried next run)" if result.analysis_errors else "",
                    result.skipped, result.reconciled,
                    f": {result.error}" if result.error else "",
                )
                if args.dry_run:
                    # One line per clip is right for a capped run and noise
                    # for a backfill of thousands: show the newest few and
                    # the oldest, with the count, unless asked for all.
                    planned = result.planned
                    shown = planned if args.verbose or len(planned) <= 12 else planned[:10] + planned[-2:]
                    for i, item in enumerate(shown):
                        if not args.verbose and len(planned) > 12 and i == 10:
                            logger.info("  ... %d more (--verbose lists them) ...", len(planned) - 12)
                        logger.info("  would %s %s/%s (%d KB)", item["action"], camera["id"], item["id"], item.get("size", 0) // 1024)
                if result.disk_low and not retention_ran:
                    # Free what the rules allow, once, then carry on with the
                    # remaining cameras. If it's still low they'll each stop
                    # at their first clip and record it.
                    logger.info("disk low: running retention before the next camera")
                    retention.enforce(index, config, now=now, disk_free=disk_free, dry_run=args.dry_run)
                    retention_ran = True
            freed = retention.enforce(index, config, now=now, disk_free=disk_free, dry_run=args.dry_run)
            logger.info(
                "total: %s %d clips (%d MB), refreshed %d, skipped %d; retention %s %d MB%s",
                "would copy" if args.dry_run else "copied",
                totals["copied"], totals["bytes"] // 1_048_576, totals["refreshed"], totals["skipped"],
                "would free" if args.dry_run else "freed", freed // 1_048_576,
                "" if not args.dry_run else " (dry run, nothing written)",
            )
            if not args.dry_run:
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


def cmd_analyze(args: argparse.Namespace, config: ArchiveConfig, *, now: datetime) -> int:
    detector = _DETECTOR_FACTORY(config)
    if detector is None:
        return EXIT_FAILURE
    # Same lock as sync: both write frames/ and the index, and sync's
    # retention may prune a clip this is analyzing. --compare only reads
    # clips, but takes it too so a prune can't pull a video out from under it.
    lock = _Lock(config.lock_path)
    if not lock.acquire():
        logger.info("another sync or analyze holds %s; try again later", config.lock_path)
        return EXIT_OK
    try:
        return _cmd_analyze_locked(args, config, detector, now=now)
    finally:
        lock.release()


def _cmd_analyze_locked(args: argparse.Namespace, config: ArchiveConfig, detector: Any, *, now: datetime) -> int:
    since_ts = None
    if args.since:
        try:
            since_ts = int(datetime.fromisoformat(args.since).astimezone().timestamp())
        except ValueError:
            logger.error("--since must be YYYY-MM-DD")
            return EXIT_FAILURE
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
        if args.limit:
            sql += " LIMIT ?"
            params.append(int(args.limit))
        rows = [dict(r) for r in index.conn.execute(sql, params)]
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
        for row in rows:
            clip_dir = config.clips_dir / row["camera_id"] / row["id"]
            if not (clip_dir / "video.mp4").is_file():
                continue
            analyze.analyze_clip(clip_dir, row["camera_id"], row["id"], index=index, detector=detector, now=now)
            done += 1
        logger.info("analyzed %d clip(s)", done)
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


def cmd_stats(config: ArchiveConfig, *, disk_free: Callable[[Path], int]) -> int:
    with ArchiveIndex(config.db_path) as index:
        rows = index.stats()
        total = index.total_bytes()
    print(f"{'camera':<12} {'clips':>6} {'saved':>6} {'GB':>7}  {'oldest':<25} {'newest':<25} last sync")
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
        if args.command == "sync":
            return cmd_sync(args, config, cameras, now=now, http_for=http_for, ntfy=ntfy, disk_free=disk_free)
        if args.command == "stats":
            return cmd_stats(config, disk_free=disk_free)
        if args.command == "analyze":
            return cmd_analyze(args, config, now=now)
        return EXIT_FAILURE
    except Exception as exc:  # noqa: BLE001 - the timer needs a non-zero exit, not a traceback alone
        logger.exception("sync failed")
        alerts.run_alert(
            config.alert_state_path,
            cause="crash",
            topic=config.ntfy_topic,
            message=f"The archive sync crashed: {type(exc).__name__}: {exc}",
            now=now,
            http=ntfy,
        )
        return EXIT_FAILURE


if __name__ == "__main__":
    sys.exit(main())
