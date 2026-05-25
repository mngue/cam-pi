import json
import logging
import shutil
import threading
import time
import urllib.request
from datetime import datetime
from enum import Enum
from pathlib import Path

import cv2
import psutil

from camera import get_camera
from detection import get_detector
from motion import MotionDetector
from settings import get_settings

logger = logging.getLogger(__name__)


class CameraState(Enum):
    STREAMING = "streaming"
    MONITORING = "monitoring"
    RECORDING = "recording"


class CameraStateMachine:
    def __init__(self, recordings_dir: str = "recordings"):
        self.recordings_dir = Path(recordings_dir)
        self.recordings_dir.mkdir(exist_ok=True)
        self._migrate_recordings()

        self.presence_timeout = 5.0
        self.streaming_timeout = 30.0

        self._state = CameraState.MONITORING
        self._viewer_count = 0
        self._last_viewer_time = 0.0
        self._last_viewer_heartbeat = 0.0
        self._lock = threading.Lock()
        self._motion_detector = MotionDetector()
        self._monitor_thread: threading.Thread | None = None
        self._running = False
        self._last_notification_time = 0.0

        # Recordings cache — rebuilt from disk only when recordings are mutated.
        # None means the cache is dirty and must be rebuilt on next get_recordings() call.
        self._recordings_cache: list[dict] | None = None
        self._cache_lock = threading.Lock()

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

    def _invalidate_cache(self):
        with self._cache_lock:
            self._recordings_cache = None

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

    def stop(self):
        self._running = False
        if self._monitor_thread:
            self._monitor_thread.join(timeout=2.0)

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
            "State: %s | CPU: %.1f%% | Temp: %.1f°C | Mem: %.1f MB (sys %.0f%%) | "
            "Disk free: %.1f GB",
            self._state.value,
            cpu,
            temp_c,
            mem.rss / 1_048_576,
            sys_mem.percent,
            disk.free / 1_073_741_824,
        )

    def _monitor_loop(self):
        camera = get_camera()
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

            # State transitions
            if current_state == CameraState.STREAMING:
                if viewer_count == 0 and time_since_viewer >= self.presence_timeout:
                    camera.stop()
                    with self._lock:
                        self._set_state(CameraState.MONITORING)
                elif viewer_count > 0 and time_since_heartbeat >= self.streaming_timeout:
                    logger.warning(
                        "No viewer heartbeat for %.0fs, resetting %d stale viewer(s)",
                        time_since_heartbeat,
                        viewer_count,
                    )
                    camera.stop()
                    with self._lock:
                        self._viewer_count = 0
                        self._set_state(CameraState.MONITORING)
                time.sleep(0.5)

            elif current_state == CameraState.MONITORING:
                if viewer_count > 0:
                    with self._lock:
                        self._set_state(CameraState.STREAMING)
                    continue

                settings = get_settings()
                if not settings.motion_detection_enabled:
                    time.sleep(2)
                    continue

                # Start camera, capture two frames, then stop
                # to free GPU/CMA memory during sleep
                camera.start()
                frame_a = camera.capture_frame()
                time.sleep(1)
                frame_b = camera.capture_frame()
                camera.stop()

                if self._motion_detector.detect(
                    frame_a, frame_b,
                    settings.motion_threshold,
                    settings.motion_min_area,
                ):
                    with self._lock:
                        self._set_state(CameraState.RECORDING)
                    logger.info("Motion detected, starting recording")
                    self._record(thumbnail_frame=frame_b)
                else:
                    time.sleep(2)

            elif current_state == CameraState.RECORDING:
                # Recording handled by _record(), just wait
                time.sleep(0.1)

    def _notify(self, message: str):
        settings = get_settings()
        if not settings.notifications_enabled or not settings.ntfy_topic:
            return
        now = time.time()
        if now - self._last_notification_time < settings.notification_cooldown:
            logger.debug("Notification suppressed (cooldown): %s", message)
            return
        self._last_notification_time = now
        try:
            logger.debug("Sending notification: %s", message)
            req = urllib.request.Request(
                f"https://ntfy.sh/{settings.ntfy_topic}",
                data=message.encode(),
                headers={"Title": "Cat Cam"},
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            logger.warning("Failed to send notification: %s", e)

    def _record(self, thumbnail_frame: bytes | None = None):
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        rec_dir = self.recordings_dir / timestamp
        rec_dir.mkdir(exist_ok=True)
        filepath = rec_dir / "video.mp4"

        if thumbnail_frame:
            (rec_dir / "thumbnail.jpg").write_bytes(thumbnail_frame)

        self._notify(f"Motion detected at {timestamp.replace('_', ' ')}")

        camera = get_camera()
        camera.start()
        camera.record_video(str(filepath), get_settings().recording_duration)
        camera.stop()
        self._free_disk_space()

        with self._lock:
            if self._viewer_count > 0:
                self._set_state(CameraState.STREAMING)
            else:
                self._set_state(CameraState.MONITORING)

        self._invalidate_cache()

        # Analysis runs in background after state transition completes
        threading.Thread(
            target=self._analyze_recording, args=(rec_dir,), daemon=True
        ).start()

    def _analyze_recording(self, rec_dir: Path):
        """Scan 10 evenly-spaced frames from the saved video and write detections.json."""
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
                detection_frames.append({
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
                })

            result = {
                "has_human": has_human,
                "has_cat": has_cat,
                "analyzed_at": datetime.now().isoformat(timespec="seconds"),
                "frames": detection_frames,
            }
            (rec_dir / "detections.json").write_text(json.dumps(result, indent=2))
            self._invalidate_cache()
            logger.info(
                "Detection analysis complete for %s: human=%s cat=%s (%d frame(s) with detections)",
                rec_dir.name, has_human, has_cat, len(detection_frames),
            )
        except Exception:
            logger.exception("Detection analysis failed for %s", rec_dir.name)
        finally:
            cap.release()

    def _free_disk_space(self, min_bytes: int = 1_073_741_824):
        """Delete oldest recordings if free disk space is below 1 GB,
        and delete recordings older than retention_days."""
        rec_dirs = sorted(
            d for d in self.recordings_dir.iterdir()
            if d.is_dir() and (d / "video.mp4").exists()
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
                            rec_dir.name, settings.retention_days,
                        )
                        shutil.rmtree(rec_dir)
                        rec_dirs.remove(rec_dir)
                except ValueError:
                    continue

        deleted_any = False
        while rec_dirs:
            free = shutil.disk_usage(self.recordings_dir).free
            if free >= min_bytes:
                break
            oldest = rec_dirs.pop(0)
            logger.warning(
                "Low disk space (%d MB free), deleting %s",
                free // 1_048_576, oldest.name,
            )
            shutil.rmtree(oldest)
            deleted_any = True
        if deleted_any:
            self._invalidate_cache()

    def _build_recordings_cache(self) -> list[dict]:
        """Scan recordings directory and build the full sorted list. Expensive — call rarely."""
        recordings = []
        for rec_dir in sorted(
            (d for d in self.recordings_dir.iterdir() if d.is_dir() and (d / "video.mp4").exists()),
            reverse=True,
        ):
            try:
                dt = datetime.strptime(rec_dir.name, "%Y-%m-%d_%H-%M-%S")
                timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                timestamp = rec_dir.name

            # Sum only direct children (video, thumbnail, detections.json) plus the
            # frames/ subdirectory in a single pass — avoids a recursive rglob walk.
            size = 0
            for entry in rec_dir.iterdir():
                if entry.is_file():
                    size += entry.stat().st_size
                elif entry.is_dir():
                    size += sum(f.stat().st_size for f in entry.iterdir() if f.is_file())

            has_human = False
            has_cat = False
            analyzed = False
            det_path = rec_dir / "detections.json"
            if det_path.exists():
                try:
                    det_data = json.loads(det_path.read_text())
                    has_human = bool(det_data.get("has_human", False))
                    has_cat = bool(det_data.get("has_cat", False))
                    analyzed = True
                except Exception:
                    pass

            recordings.append({
                "id": rec_dir.name,
                "filename": "video.mp4",
                "timestamp": timestamp,
                "size": size,
                "has_thumbnail": (rec_dir / "thumbnail.jpg").exists(),
                "has_human": has_human,
                "has_cat": has_cat,
                "analyzed": analyzed,
            })
        return recordings

    def get_recordings(self, limit: int = 0, before: str | None = None, after: str | None = None) -> list[dict]:
        with self._cache_lock:
            if self._recordings_cache is None:
                self._recordings_cache = self._build_recordings_cache()
            recordings = self._recordings_cache

        if after:
            recordings = [r for r in recordings if r["timestamp"] > after]
        if before:
            recordings = [r for r in recordings if r["timestamp"] < before]
        if limit > 0:
            return recordings[: limit + 1]
        return recordings

    def delete_recordings(self, ids: list[str]) -> list[str]:
        """Delete recording subdirectories by ID and invalidate the cache."""
        deleted = []
        for rec_id in ids:
            rec_dir = self.recordings_dir / rec_id
            # Verify the path stays within recordings_dir (path traversal guard)
            if rec_dir.resolve().parent != self.recordings_dir.resolve():
                continue
            if rec_dir.is_dir():
                shutil.rmtree(rec_dir)
                deleted.append(rec_id)
        if deleted:
            self._invalidate_cache()
        return deleted


# Singleton
_state_machine: CameraStateMachine | None = None


def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
