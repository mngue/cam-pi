import io
import threading
import time
from typing import Generator

from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import FfmpegOutput


class Camera:
    def __init__(self, resolution: tuple[int, int] = (1024, 768), framerate: int = 10):
        self.resolution = resolution
        self.framerate = framerate
        self.picam2 = Picamera2()
        self._lock = threading.Lock()
        self._frame: bytes | None = None
        self._running = False
        self._configure()

    def _configure(self):
        config = self.picam2.create_video_configuration(
            main={"size": self.resolution, "format": "RGB888"},
            controls={"FrameRate": self.framerate},
            buffer_count=2,
        )
        self.picam2.configure(config)

    def start(self):
        with self._lock:
            if not self._running:
                self.picam2.start()
                self._running = True

    def stop(self):
        with self._lock:
            if self._running:
                self.picam2.stop()
                self._running = False

    def capture_frame(self) -> bytes:
        """Capture a single JPEG frame."""
        buffer = io.BytesIO()
        self.picam2.capture_file(buffer, format="jpeg")
        return buffer.getvalue()

    def stream_frames(
        self,
        timeout: float = 65.0,
    ) -> Generator[bytes, None, None]:
        """Generate JPEG frames continuously.

        Args:
            timeout: Max seconds to stream before stopping.
        """
        interval = 1.0 / self.framerate
        buffer = io.BytesIO()
        deadline = time.time() + timeout
        while self._running:
            if time.time() >= deadline:
                break
            start = time.time()
            buffer.seek(0)
            buffer.truncate()
            self.picam2.capture_file(buffer, format="jpeg")
            yield buffer.getvalue()
            elapsed = time.time() - start
            if elapsed < interval:
                time.sleep(interval - elapsed)

    def record_video(self, filepath: str, duration: float = 30.0):
        """Record H264 video to MP4 file."""
        encoder = H264Encoder()
        output = FfmpegOutput(filepath, audio=True, audio_device="hw:3,0")
        self.picam2.start_encoder(encoder, output)
        time.sleep(duration)
        self.picam2.stop_encoder()


# Singleton instance
_camera: Camera | None = None


def get_camera() -> Camera:
    global _camera
    if _camera is None:
        _camera = Camera()
        _camera.start()
    return _camera
