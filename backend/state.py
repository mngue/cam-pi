import os
import threading
import time
from datetime import datetime
from enum import Enum
from pathlib import Path

from camera import get_camera
from motion import MotionDetector


class CameraState(Enum):
    STREAMING = "streaming"
    MONITORING = "monitoring"
    RECORDING = "recording"


class CameraStateMachine:
    def __init__(
        self,
        recordings_dir: str = "recordings",
        recording_duration: float = 30.0,
        presence_timeout: float = 5.0,
    ):
        self.recordings_dir = Path(recordings_dir)
        self.recordings_dir.mkdir(exist_ok=True)

        self.recording_duration = recording_duration
        self.presence_timeout = presence_timeout

        self._state = CameraState.MONITORING
        self._viewer_count = 0
        self._last_viewer_time = 0.0
        self._lock = threading.Lock()
        self._motion_detector = MotionDetector()
        self._monitor_thread: threading.Thread | None = None
        self._running = False

    @property
    def state(self) -> CameraState:
        with self._lock:
            return self._state

    @property
    def viewer_count(self) -> int:
        with self._lock:
            return self._viewer_count

    def viewer_connected(self):
        with self._lock:
            self._viewer_count += 1
            self._last_viewer_time = time.time()
            if self._state == CameraState.MONITORING:
                self._state = CameraState.STREAMING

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

    def _monitor_loop(self):
        camera = get_camera()

        while self._running:
            with self._lock:
                current_state = self._state
                viewer_count = self._viewer_count
                time_since_viewer = time.time() - self._last_viewer_time

            # State transitions
            if current_state == CameraState.STREAMING:
                if viewer_count == 0 and time_since_viewer >= self.presence_timeout:
                    with self._lock:
                        self._state = CameraState.MONITORING
                        self._motion_detector.reset()
                time.sleep(0.5)

            elif current_state == CameraState.MONITORING:
                if viewer_count > 0:
                    with self._lock:
                        self._state = CameraState.STREAMING
                    continue

                # Check for motion
                frame = camera.capture_frame()
                if self._motion_detector.detect(frame):
                    with self._lock:
                        self._state = CameraState.RECORDING
                    self._record()
                else:
                    time.sleep(0.1)

            elif current_state == CameraState.RECORDING:
                # Recording handled by _record(), just wait
                time.sleep(0.1)

    def _record(self):
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        filepath = self.recordings_dir / f"{timestamp}.mp4"

        camera = get_camera()
        camera.record_video(str(filepath), self.recording_duration)

        with self._lock:
            # After recording, check if viewer connected during recording
            if self._viewer_count > 0:
                self._state = CameraState.STREAMING
            else:
                self._state = CameraState.MONITORING
                self._motion_detector.reset()

    def get_recordings(self) -> list[dict]:
        recordings = []
        for f in sorted(self.recordings_dir.glob("*.mp4"), reverse=True):
            stat = f.stat()
            recordings.append({
                "id": f.stem,
                "filename": f.name,
                "timestamp": f.stem.replace("_", " ").replace("-", ":", 2),
                "size": stat.st_size,
            })
        return recordings


# Singleton
_state_machine: CameraStateMachine | None = None


def get_state_machine() -> CameraStateMachine:
    global _state_machine
    if _state_machine is None:
        _state_machine = CameraStateMachine()
        _state_machine.start()
    return _state_machine
