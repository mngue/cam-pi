import logging
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import psutil

from catcam.camera import get_camera
from catcam.config.settings import get_settings
from catcam.monitoring import resource_repository
from catcam.monitoring.motion import MotionDetector
from catcam.monitoring.resources import (
    build_daily_resource_report,
    build_resource_sample,
    build_resource_summary,
)
from catcam.recordings import repository as db
from catcam.recordings import storage
from catcam.recordings.analyzer import RecordingAnalyzer
from catcam.recordings.thumbnails import SMALL_THUMBNAIL_NAME, write_small_thumbnail
from catcam.recordings.timestamps import to_api
from catcam.state.notifications import send_ntfy_message
from catcam.state.types import CameraState
from catcam import upload
from catcam.upload.config import load_upload_config

logger = logging.getLogger(__name__)


def _resource_summary_windows(hours: int) -> tuple[tuple[str, int], ...]:
    windows: list[tuple[str, int]] = []
    if hours > 1:
        windows.append(("1h", 3600))
    if hours % 24 == 0:
        days = hours // 24
        label = "24h" if days == 1 else f"{days}d"
    else:
        label = f"{hours}h"
    window = (label, hours * 3600)
    if window not in windows:
        windows.append(window)
    return tuple(windows)


class CameraStateMachine:
    def __init__(self, recordings_dir: str = "recordings", db_path: Path | None = None):
        self.recordings_dir = Path(recordings_dir)
        self.recordings_dir.mkdir(exist_ok=True)
        self._migrate_recordings()

        # SQLite index lives next to the recordings dir. Schema is created on
        # first call; the DB is *not* populated from disk on startup — run
        # scripts/index_recordings.py once per Pi to seed it.
        db.init_db(db_path or self.recordings_dir.parent / "recordings.db")

        self.presence_timeout = 5.0
        self.streaming_timeout = 30.0

        self._state = CameraState.MONITORING
        self._viewer_count = 0
        self._last_viewer_time = 0.0
        self._last_viewer_heartbeat = 0.0
        self._lock = threading.Lock()
        self._motion_detector = MotionDetector()
        self._monitor_thread: threading.Thread | None = None
        self._resource_thread: threading.Thread | None = None
        self._recording_thread: threading.Thread | None = None
        self._running = False
        self._last_notification_time = 0.0
        self._last_daily_resource_report_date: str | None = None
        self._started_at = time.time()
        self._resource_sample_interval = 60.0
        self._resource_retention_seconds = 7 * 24 * 60 * 60

    @property
    def state(self) -> CameraState:
        with self._lock:
            return self._state

    @property
    def viewer_count(self) -> int:
        with self._lock:
            return self._viewer_count

    def _set_state(self, new_state: CameraState):
        """Update state and log the transition."""
        old = self._state
        if old != new_state:
            self._state = new_state
            logger.info("State: %s -> %s", old.value, new_state.value)

    def viewer_connected(self):
        with self._lock:
            self._viewer_count += 1
            self._last_viewer_time = time.time()
            self._last_viewer_heartbeat = time.time()
            if self._state == CameraState.MONITORING:
                self._set_state(CameraState.STREAMING)

    def viewer_heartbeat(self):
        """Called on each frame sent to confirm a viewer is still consuming."""
        with self._lock:
            self._last_viewer_heartbeat = time.time()

    def viewer_disconnected(self):
        with self._lock:
            self._viewer_count = max(0, self._viewer_count - 1)
            if self._viewer_count == 0:
                self._last_viewer_time = time.time()

    def start_manual_recording(self) -> bool:
        """Start a recording clip on demand.

        Returns False if a recording is already in progress.
        """
        with self._lock:
            if self._state == CameraState.RECORDING:
                return False
            self._set_state(CameraState.RECORDING)

        self._recording_thread = threading.Thread(
            target=self._record,
            kwargs={"trigger": "Manual recording"},
            daemon=True,
        )
        self._recording_thread.start()
        return True

    def _migrate_recordings(self):
        """Move flat {stem}.mp4 + {stem}.jpg files into {stem}/video.mp4 + {stem}/thumbnail.jpg."""
        for mp4 in list(self.recordings_dir.glob("*.mp4")):
            stem = mp4.stem
            target_dir = self.recordings_dir / stem
            if target_dir.exists() and (target_dir / "video.mp4").exists():
                # Already fully migrated — clean up any stale flat files
                mp4.unlink(missing_ok=True)
                mp4.with_suffix(".jpg").unlink(missing_ok=True)
                continue
            if not target_dir.exists():
                target_dir.mkdir()
            mp4.rename(target_dir / "video.mp4")
            jpg = mp4.with_suffix(".jpg")
            if jpg.exists():
                jpg.rename(target_dir / "thumbnail.jpg")
            logger.info("Migrated recording %s to subdirectory layout", stem)

    def start(self):
        self._running = True
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()
        self._resource_thread = threading.Thread(target=self._resource_loop, daemon=True)
        self._resource_thread.start()

    def stop(self):
        self._running = False
        if self._monitor_thread:
            self._monitor_thread.join(timeout=2.0)
        if self._resource_thread:
            self._resource_thread.join(timeout=2.0)

    def _log_system_stats(self):
        proc = psutil.Process()
        mem = proc.memory_info()
        cpu = proc.cpu_percent(interval=None)
        sys_mem = psutil.virtual_memory()
        disk = shutil.disk_usage(self.recordings_dir)
        temps = psutil.sensors_temperatures()
        cpu_temp = temps.get("cpu_thermal", [{}])[0]
        temp_c = getattr(cpu_temp, "current", 0)
        logger.debug(
            "State: %s | CPU: %.1f%% | Temp: %.1f°C | Mem: %.1f MB (sys %.0f%%) | Disk free: %.1f GB",
            self._state.value,
            cpu,
            temp_c,
            mem.rss / 1_048_576,
            sys_mem.percent,
            disk.free / 1_073_741_824,
        )

    def _check_motion(self, camera, settings, previous_frame: bytes | None):
        """Sample one frame from the running camera pipeline and detect motion."""
        try:
            camera.start_monitoring_pipeline(settings.pre_record_seconds)
        except Exception:
            logger.exception("Pre-roll monitoring pipeline failed; using camera-only motion frame")
        current_frame = camera.capture_detection_frame()

        if previous_frame is None:
            return current_frame, False, None

        detected = self._motion_detector.detect(
            previous_frame,
            current_frame,
            settings.motion_threshold,
            settings.motion_min_area,
            settings.motion_ignore_zones,
        )
        return current_frame, detected, current_frame if detected else None

    def _monitor_loop(self):
        camera = get_camera()
        previous_motion_frame: bytes | None = None
        # Initialise cpu_percent tracking
        psutil.Process().cpu_percent(interval=None)

        while self._running:
            self._log_system_stats()

            with self._lock:
                current_state = self._state
                viewer_count = self._viewer_count
                now = time.time()
                time_since_viewer = now - self._last_viewer_time
                time_since_heartbeat = now - self._last_viewer_heartbeat

            if current_state == CameraState.STREAMING:
                if viewer_count == 0 and time_since_viewer >= self.presence_timeout:
                    with self._lock:
                        self._set_state(CameraState.MONITORING)
                    current_state = CameraState.MONITORING
                elif viewer_count > 0 and time_since_heartbeat >= self.streaming_timeout:
                    logger.warning(
                        "No viewer heartbeat for %.0fs, resetting %d stale viewer(s)",
                        time_since_heartbeat,
                        viewer_count,
                    )
                    with self._lock:
                        self._viewer_count = 0
                        self._set_state(CameraState.MONITORING)
                    viewer_count = 0
                    current_state = CameraState.MONITORING
            elif current_state == CameraState.MONITORING and viewer_count > 0:
                with self._lock:
                    self._set_state(CameraState.STREAMING)
                current_state = CameraState.STREAMING

            settings = get_settings()

            if not settings.motion_detection_enabled:
                previous_motion_frame = None
                camera.stop_monitoring_pipeline(stop_camera=viewer_count == 0)
                time.sleep(2)
                continue

            if current_state in (CameraState.MONITORING, CameraState.STREAMING):
                try:
                    previous_motion_frame, detected, thumbnail = self._check_motion(
                        camera,
                        settings,
                        previous_motion_frame,
                    )
                except Exception:
                    logger.exception("Motion check failed")
                    previous_motion_frame = None
                    time.sleep(1)
                    continue
                if detected:
                    should_record = False
                    with self._lock:
                        if self._state != CameraState.RECORDING:
                            self._set_state(CameraState.RECORDING)
                            should_record = True
                    if should_record:
                        logger.info("Motion detected, starting pre-roll recording")
                        self._record(thumbnail_frame=thumbnail)
                    previous_motion_frame = None
                else:
                    time.sleep(1)

            elif current_state == CameraState.RECORDING:
                # Recording handled by _record(), just wait
                time.sleep(0.1)

    def _resource_loop(self):
        while self._running:
            try:
                self.record_resource_sample()
                self.check_daily_resource_report()
            except Exception:
                logger.exception("Resource sample failed")
            time.sleep(self._resource_sample_interval)

    def record_resource_sample(self, now: float | None = None) -> None:
        current_time = time.time() if now is None else now
        sampled_at = datetime.fromtimestamp(current_time)
        timestamp = sampled_at.isoformat(timespec="seconds")
        cutoff = (
            sampled_at - timedelta(seconds=self._resource_retention_seconds)
        ).isoformat(timespec="seconds")
        health = self.get_health()
        sample = build_resource_sample(
            timestamp=timestamp,
            mode=self.state.value,
            viewer_count=self.viewer_count,
            recording_count=db.count_recordings(),
            health=health,
        )
        resource_repository.insert_resource_sample(sample)
        resource_repository.prune_resource_samples(cutoff)

    def _notify(self, message: str, title: str = "Cat Cam", ignore_cooldown: bool = False):
        settings = get_settings()
        if not settings.notifications_enabled or not settings.ntfy_topic:
            return
        now = time.time()
        if not ignore_cooldown and now - self._last_notification_time < settings.notification_cooldown:
            logger.debug("Notification suppressed (cooldown): %s", message)
            return
        if not ignore_cooldown:
            self._last_notification_time = now
        logger.debug("Sending notification: %s", message)
        send_ntfy_message(settings.ntfy_topic, title, message)

    def _record(self, thumbnail_frame: bytes | None = None, trigger: str = "Motion detected"):
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        rec_dir = self.recordings_dir / timestamp
        rec_dir.mkdir(exist_ok=True)
        filepath = rec_dir / "video.mp4"

        if thumbnail_frame:
            (rec_dir / "thumbnail.jpg").write_bytes(thumbnail_frame)
            # The list is served the downscaled copy, so write one now rather
            # than shipping a full-resolution frame until analysis promotes.
            # Best-effort: the route falls back to thumbnail.jpg without it.
            try:
                write_small_thumbnail(thumbnail_frame, rec_dir / SMALL_THUMBNAIL_NAME)
            except Exception:
                logger.exception("Could not write a small thumbnail for %s", timestamp)

        self._notify(f"{trigger} at {timestamp.replace('_', ' ')}")

        settings = get_settings()
        camera = get_camera()
        recording_succeeded = False
        try:
            camera.record_with_preroll(
                str(filepath),
                settings.recording_duration,
                settings.pre_record_seconds,
            )
            recording_succeeded = filepath.exists()
            if not recording_succeeded:
                logger.warning("Recording finished without creating %s", filepath)
        except Exception:
            logger.exception("Recording failed for %s", filepath)
        finally:
            with self._lock:
                if self._viewer_count > 0:
                    self._set_state(CameraState.STREAMING)
                else:
                    self._set_state(CameraState.MONITORING)

        if not recording_succeeded:
            return

        self._free_disk_space()

        try:
            size = storage.directory_size(rec_dir)
            db.insert_recording(
                timestamp,
                datetime.strptime(timestamp, "%Y-%m-%d_%H-%M-%S").strftime("%Y-%m-%d %H:%M:%S"),
                size,
                (rec_dir / "thumbnail.jpg").exists(),
            )
        except Exception:
            logger.exception("Failed to insert recording %s into DB", timestamp)
        upload.notify_new_clip()

        if not get_settings().inference_enabled:
            logger.debug("Inference disabled; skipping analysis of %s", timestamp)
            return

        # Analysis runs in background after state transition completes
        analyzer = RecordingAnalyzer()
        threading.Thread(target=analyzer.analyze, args=(rec_dir,), daemon=True).start()

    def _free_disk_space(self, min_bytes: int = 1_073_741_824, emergency_bytes: int = 268_435_456):
        """Delete oldest recordings if free disk space is below 1 GB,
        and delete recordings older than retention_days.

        Saved recordings are never deleted by any rule. On a Pi that pushes
        to jupiter (an "upload" block in config.json), a clip that jupiter
        hasn't confirmed is deleted only when free space falls under
        emergency_bytes, and that is logged as a loss; with
        delete_after_upload on, confirmed clips older than keep_local_days
        go first.
        """
        saved = db.saved_ids()
        rec_dirs = sorted(
            d
            for d in self.recordings_dir.iterdir()
            if d.is_dir() and (d / "video.mp4").exists() and d.name not in saved
        )
        upload_config = load_upload_config()
        # Age and low disk may take any clip the queue is done with (rejected
        # included); delete_after_upload only ones jupiter actually has.
        uploaded = db.finished_upload_ids() if upload_config is not None else None
        confirmed = db.uploaded_ids() if upload_config is not None else set()

        def remove(rec_dir: Path) -> None:
            storage.remove_recording_dir(rec_dir)
            db.delete_recording(rec_dir.name)
            rec_dirs.remove(rec_dir)

        now = datetime.now()

        def age_days(rec_dir: Path) -> int | None:
            try:
                return (now - datetime.strptime(rec_dir.name, "%Y-%m-%d_%H-%M-%S")).days
            except ValueError:
                return None

        settings = get_settings()
        if settings.retention_days > 0:
            for rec_dir in list(rec_dirs):
                days = age_days(rec_dir)
                if days is None or days <= settings.retention_days:
                    continue
                if uploaded is not None and rec_dir.name not in uploaded:
                    # jupiter hasn't got it yet: age is no reason to lose it.
                    continue
                logger.info("Retention: deleting %s (older than %d days)", rec_dir.name, settings.retention_days)
                remove(rec_dir)

        if upload_config is not None and upload_config.delete_after_upload:
            for rec_dir in list(rec_dirs):
                days = age_days(rec_dir)
                if days is not None and days >= upload_config.keep_local_days and rec_dir.name in confirmed:
                    logger.info("Uploaded: deleting %s (on jupiter, older than %d days)", rec_dir.name, upload_config.keep_local_days)
                    remove(rec_dir)

        # Low disk: oldest first, but on a pushing Pi the clips jupiter has
        # come before the ones it doesn't, whatever their age.
        if uploaded is not None:
            rec_dirs = [d for d in rec_dirs if d.name in uploaded] + [d for d in rec_dirs if d.name not in uploaded]
        while rec_dirs:
            free = shutil.disk_usage(self.recordings_dir).free
            if free >= min_bytes:
                break
            oldest = rec_dirs[0]
            if uploaded is not None and oldest.name not in uploaded:
                if free >= emergency_bytes:
                    logger.warning(
                        "Low disk space (%d MB free) but every remaining clip is still waiting for jupiter; "
                        "keeping them until %d MB",
                        free // 1_048_576, emergency_bytes // 1_048_576,
                    )
                    return
                logger.error("Deleting %s before it was uploaded: %d MB free", oldest.name, free // 1_048_576)
            else:
                logger.warning("Low disk space (%d MB free), deleting %s", free // 1_048_576, oldest.name)
            remove(oldest)
        else:
            free = shutil.disk_usage(self.recordings_dir).free
            if free < min_bytes:
                logger.warning(
                    "Low disk space (%d MB free) but only saved recordings remain; "
                    "nothing left to delete",
                    free // 1_048_576,
                )

    def get_recordings(
        self,
        limit: int = 0,
        before: str | None = None,
        after: str | None = None,
        subject: str | None = None,
        saved: bool | None = None,
    ) -> list[dict]:
        return db.list_recordings(
            limit=limit, before=before, after=after, subject=subject, saved=saved
        )

    def get_health(self) -> dict:
        from catcam.monitoring import health
        from catcam.camera import is_audio_available

        latest = self.get_recordings(limit=1)
        last_recording_time = to_api(latest[0]["timestamp"]) if latest else None
        return health.build_health_snapshot(
            recordings_dir=self.recordings_dir,
            started_at=self._started_at,
            now=time.time(),
            audio_available=is_audio_available(),
            last_recording_time=last_recording_time,
            recent_errors=health.recent_error_handler.records(),
        )

    def get_resource_summary(self, hours: int = 24) -> dict:
        bounded_hours = min(max(hours, 1), 24 * 7)
        now = datetime.now()
        since = (now - timedelta(hours=bounded_hours)).isoformat(timespec="seconds")
        rows = resource_repository.list_resource_samples(since=since)
        return build_resource_summary(
            rows,
            generated_at=now.isoformat(timespec="seconds"),
            windows=_resource_summary_windows(bounded_hours),
        )

    def get_daily_resource_report(self, date: str | None = None) -> dict:
        report_date = date or datetime.now().date().isoformat()
        start = f"{report_date}T00:00:00"
        end = f"{report_date}T23:59:59"
        rows = [
            row
            for row in resource_repository.list_resource_samples(since=start)
            if row["timestamp"] <= end
        ]
        return build_daily_resource_report(rows, date=report_date)

    def check_daily_resource_report(self, now: datetime | None = None) -> None:
        settings = get_settings()
        if (
            not settings.notifications_enabled
            or not settings.ntfy_topic
            or not settings.daily_resource_report_enabled
        ):
            return

        current = now or datetime.now()
        report_date = current.date().isoformat()
        if self._last_daily_resource_report_date == report_date:
            return
        configured_hour, configured_minute = (
            int(part) for part in settings.daily_resource_report_time.split(":", 1)
        )
        if (current.hour, current.minute) < (configured_hour, configured_minute):
            return

        report = self.get_daily_resource_report(date=report_date)
        self._notify(
            report["ntfy_digest"],
            title="Cat Cam Daily Report",
            ignore_cooldown=True,
        )
        self._last_daily_resource_report_date = report_date

    def delete_recordings(self, ids: list[str]) -> tuple[list[str], list[str]]:
        """Delete recording subdirectories by ID and remove their DB rows.

        Returns ``(deleted, skipped)``; saved recordings are skipped, never deleted.
        """
        deleted: list[str] = []
        skipped: list[str] = []
        saved = db.saved_ids()
        for rec_id in ids:
            if rec_id in saved:
                skipped.append(rec_id)
                continue
            rec_dir = storage.safe_recording_dir(self.recordings_dir, rec_id)
            if rec_dir is None:
                continue
            if rec_dir.is_dir():
                storage.remove_recording_dir(rec_dir)
                deleted.append(rec_id)
        if deleted:
            db.delete_recordings(deleted)
        return deleted, skipped


# Singleton
_state_machine: CameraStateMachine | None = None


def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
