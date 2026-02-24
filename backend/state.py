import logging
import shutil
import threading
import time
import urllib.request
from datetime import datetime
from enum import Enum
from pathlib import Path

import psutil

from camera import get_camera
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
        filepath = self.recordings_dir / f"{timestamp}.mp4"

        if thumbnail_frame:
            thumb_path = self.recordings_dir / f"{timestamp}.jpg"
            thumb_path.write_bytes(thumbnail_frame)

        self._notify(f"Motion detected at {timestamp.replace('_', ' ')}")

        camera = get_camera()
        camera.start()
        camera.record_video(str(filepath), get_settings().recording_duration)
        camera.stop()
        self._free_disk_space()

        with self._lock:
            # After recording, check if viewer connected during recording
            if self._viewer_count > 0:
                self._set_state(CameraState.STREAMING)
            else:
                self._set_state(CameraState.MONITORING)

    def _free_disk_space(self, min_bytes: int = 1_073_741_824):
        """Delete oldest recordings if free disk space is below 1 GB,
        and delete any recordings older than retention_days."""
        recordings = sorted(self.recordings_dir.glob("*.mp4"))

        # Age-based cleanup
        settings = get_settings()
        if settings.retention_days > 0:
            now = datetime.now()
            for recording in list(recordings):
                try:
                    dt = datetime.strptime(recording.stem, "%Y-%m-%d_%H-%M-%S")
                    if (now - dt).days > settings.retention_days:
                        logger.info("Retention: deleting %s (older than %d days)", recording.name, settings.retention_days)
                        recording.unlink()
                        thumb = recording.with_suffix(".jpg")
                        if thumb.exists():
                            thumb.unlink()
                        recordings.remove(recording)
                except ValueError:
                    continue

        # Space-based cleanup
        while recordings:
            free = shutil.disk_usage(self.recordings_dir).free
            if free >= min_bytes:
                break
            oldest = recordings.pop(0)
            logger.warning(
                "Low disk space (%d MB free), deleting %s",
                free // 1_048_576,
                oldest.name,
            )
            oldest.unlink()
            thumb = oldest.with_suffix(".jpg")
            if thumb.exists():
                thumb.unlink()

    def get_recordings(self, limit: int = 0, before: str | None = None, after: str | None = None) -> list[dict]:
        recordings = []
        for f in sorted(self.recordings_dir.glob("*.mp4"), reverse=True):
            stat = f.stat()
            try:
                dt = datetime.strptime(f.stem, "%Y-%m-%d_%H-%M-%S")
                timestamp = dt.strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                timestamp = f.stem
            recordings.append(
                {
                    "id": f.stem,
                    "filename": f.name,
                    "timestamp": timestamp,
                    "size": stat.st_size,
                    "has_thumbnail": f.with_suffix(".jpg").exists(),
                }
            )

        if after:
            recordings = [r for r in recordings if r["timestamp"] > after]

        if before:
            recordings = [r for r in recordings if r["timestamp"] < before]

        if limit > 0:
            return recordings[: limit + 1]  # extra item to determine has_more
        return recordings


# Singleton
_state_machine: CameraStateMachine | None = None


def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
