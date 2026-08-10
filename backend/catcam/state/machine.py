import logging
import os
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import psutil

from catcam.camera import get_camera
from catcam.config.settings import get_settings
from catcam.monitoring import resource_repository
from catcam.monitoring.detection import get_detector
from catcam.monitoring.motion import MotionDetector
from catcam.monitoring.resources import (
    build_daily_resource_report,
    build_resource_sample,
    build_resource_summary,
)
from catcam.recordings import repository as db
from catcam.recordings import storage
from catcam.recordings.thumbnails import (
    TRIGGER_FRAME_INDEX,
    Candidate,
    pick_best,
    score_detections,
    sharpness,
    trigger_candidate,
)
from catcam.state.notifications import send_ntfy_message
from catcam.state.types import CameraState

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


def _read_trigger_candidate(thumbnail_path: Path) -> Candidate | None:
    """Existing thumbnail as a ranking candidate; None if missing or unreadable."""
    try:
        return trigger_candidate(thumbnail_path.read_bytes())
    except FileNotFoundError:
        return None
    except Exception:
        logger.exception("Could not score the existing thumbnail at %s", thumbnail_path)
        return None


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
            recording_count=len(self.get_recordings()),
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

        # Analysis runs in background after state transition completes
        threading.Thread(target=self._analyze_recording, args=(rec_dir,), daemon=True).start()

    def _analyze_recording(self, rec_dir: Path):
        """Scan 10 evenly-spaced frames from the saved video and persist results to the DB."""
        video_path = rec_dir / "video.mp4"
        try:
            detector = get_detector()
        except FileNotFoundError:
            logger.warning(
                "Detection models not found; skipping analysis for %s. "
                "Run scripts/download_models.sh to enable detection.",
                rec_dir.name,
            )
            return

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            logger.warning("Could not open %s for detection analysis", video_path)
            return

        try:
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
            if total_frames <= 0:
                logger.warning("No frames found in %s, skipping analysis", video_path)
                return

            num_samples = 10
            indices = [int(i * total_frames / num_samples) for i in range(num_samples)]

            frames_dir = rec_dir / "frames"

            detection_frames = []
            candidates: list[Candidate] = []
            has_human = False
            has_cat = False

            for frame_idx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ret, bgr = cap.read()
                if not ret:
                    continue
                success, buf = cv2.imencode(".jpg", bgr)
                if not success:
                    continue
                frame_bytes = bytes(buf)

                dets = detector.detect(frame_bytes)

                # Every sampled frame is a thumbnail candidate, including ones
                # with no detections — a sharp empty frame still beats a blurry
                # one when the clip has no cat or person in it at all.
                #
                # Thumbnail selection is a nice-to-have bolted onto analysis:
                # scoring a frame must never cost the recording its detection
                # results, so a bad frame is dropped as a candidate and the loop
                # carries on.
                try:
                    candidates.append(
                        Candidate(
                            frame_index=frame_idx,
                            jpeg=frame_bytes,
                            subject_score=score_detections(dets),
                            sharpness=sharpness(bgr),
                        )
                    )
                except Exception:
                    logger.exception(
                        "Failed to score frame %d of %s as a thumbnail candidate",
                        frame_idx,
                        rec_dir.name,
                    )

                if not dets:
                    continue

                for d in dets:
                    if d.class_name == "person":
                        has_human = True
                    if d.class_name == "cat":
                        has_cat = True

                annotated = detector.annotate(frame_bytes, dets)
                thumb_name = f"{frame_idx:05d}.jpg"
                # Create frames/ directory lazily — only when we have detections to write
                frames_dir.mkdir(exist_ok=True)
                (frames_dir / thumb_name).write_bytes(annotated)

                timestamp_sec = round(frame_idx / fps, 1)
                detection_frames.append(
                    {
                        "frame_index": frame_idx,
                        "timestamp_sec": timestamp_sec,
                        "thumbnail": thumb_name,
                        "detections": [
                            {
                                "class": d.class_name,
                                "confidence": round(d.confidence, 3),
                                "box": {
                                    "x": round(d.x, 4),
                                    "y": round(d.y, 4),
                                    "w": round(d.w, 4),
                                    "h": round(d.h, 4),
                                },
                            }
                            for d in dets
                        ],
                    }
                )

            # A failed promotion degrades to "keep the existing trigger
            # thumbnail"; it must not skip the update_analysis/update_size calls
            # below, or the recording would lose analysis results it has already
            # written frames/*.jpg for.
            try:
                thumbnail_path = rec_dir / "thumbnail.jpg"
                existing = _read_trigger_candidate(thumbnail_path)
                if existing is not None:
                    candidates.append(existing)

                best = pick_best(candidates)
                if best is not None and best.frame_index != TRIGGER_FRAME_INDEX:
                    # Write beside the target and rename over it: GET
                    # /recordings/{id}/thumbnail may be reading this file right
                    # now, and a truncating write would hand that request a
                    # half-written JPEG. os.replace is atomic within a
                    # directory. It fails rather than recreating a recording
                    # directory that has been purged mid-analysis, which is why
                    # the temp file lives in the recording directory too.
                    tmp_path = rec_dir / "thumbnail.jpg.tmp"
                    try:
                        tmp_path.write_bytes(best.jpeg)
                        os.replace(tmp_path, thumbnail_path)
                    except Exception:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    db.set_has_thumbnail(rec_dir.name, True)
                    logger.info(
                        "Promoted frame %d as thumbnail for %s (subject=%.3f sharpness=%.1f)",
                        best.frame_index,
                        rec_dir.name,
                        best.subject_score,
                        best.sharpness,
                    )
                elif best is not None:
                    logger.info(
                        "Kept the trigger thumbnail for %s (sharpness=%.1f beat every sample)",
                        rec_dir.name,
                        best.sharpness,
                    )
            except Exception:
                logger.exception("Failed to promote a thumbnail for %s", rec_dir.name)

            db.update_analysis(
                rec_dir.name,
                has_human=has_human,
                has_cat=has_cat,
                analyzed_at=datetime.now().isoformat(timespec="seconds"),
                frames=detection_frames,
            )
            # Refresh size now that frames/*.jpg have been written.
            db.update_size(rec_dir.name, storage.directory_size(rec_dir))
            logger.info(
                "Detection analysis complete for %s: human=%s cat=%s (%d frame(s) with detections)",
                rec_dir.name,
                has_human,
                has_cat,
                len(detection_frames),
            )
        except Exception:
            logger.exception("Detection analysis failed for %s", rec_dir.name)
        finally:
            cap.release()

    def _free_disk_space(self, min_bytes: int = 1_073_741_824):
        """Delete oldest recordings if free disk space is below 1 GB,
        and delete recordings older than retention_days."""
        rec_dirs = sorted(
            d for d in self.recordings_dir.iterdir() if d.is_dir() and (d / "video.mp4").exists()
        )

        settings = get_settings()
        if settings.retention_days > 0:
            now = datetime.now()
            for rec_dir in list(rec_dirs):
                try:
                    dt = datetime.strptime(rec_dir.name, "%Y-%m-%d_%H-%M-%S")
                    if (now - dt).days > settings.retention_days:
                        logger.info(
                            "Retention: deleting %s (older than %d days)",
                            rec_dir.name,
                            settings.retention_days,
                        )
                        storage.remove_recording_dir(rec_dir)
                        db.delete_recording(rec_dir.name)
                        rec_dirs.remove(rec_dir)
                except ValueError:
                    continue

        while rec_dirs:
            free = shutil.disk_usage(self.recordings_dir).free
            if free >= min_bytes:
                break
            oldest = rec_dirs.pop(0)
            logger.warning(
                "Low disk space (%d MB free), deleting %s",
                free // 1_048_576,
                oldest.name,
            )
            storage.remove_recording_dir(oldest)
            db.delete_recording(oldest.name)

    def get_recordings(
        self,
        limit: int = 0,
        before: str | None = None,
        after: str | None = None,
        subject: str | None = None,
    ) -> list[dict]:
        return db.list_recordings(limit=limit, before=before, after=after, subject=subject)

    def get_health(self) -> dict:
        from catcam.monitoring import health
        from catcam.camera import is_audio_available

        latest = self.get_recordings(limit=1)
        last_recording_time = latest[0]["timestamp"] if latest else None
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

    def delete_recordings(self, ids: list[str]) -> list[str]:
        """Delete recording subdirectories by ID and remove their DB rows."""
        deleted = []
        for rec_id in ids:
            rec_dir = storage.safe_recording_dir(self.recordings_dir, rec_id)
            if rec_dir is None:
                continue
            if rec_dir.is_dir():
                storage.remove_recording_dir(rec_dir)
                deleted.append(rec_id)
        if deleted:
            db.delete_recordings(deleted)
        return deleted


# Singleton
_state_machine: CameraStateMachine | None = None


def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
