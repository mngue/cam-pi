import io
import logging
import signal
import subprocess
import threading
import time
from typing import Generator

logger = logging.getLogger(__name__)

import prctl
from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import FfmpegOutput


class AlsaFfmpegOutput(FfmpegOutput):
    """FfmpegOutput that uses ALSA instead of PulseAudio for audio capture."""

    def start(self):
        audio_input = [
            '-itsoffset', str(self.audio_sync),
            '-f', 'alsa',
            '-sample_rate', str(self.audio_samplerate),
            '-thread_queue_size', '1024',
            '-i', self.audio_device,
        ]
        video_input = [
            '-use_wallclock_as_timestamps', '1',
            '-thread_queue_size', '64',
            '-i', '-',
        ]
        audio_codec = ['-b:a', str(self.audio_bitrate), '-c:a', self.audio_codec]
        command = (
            ['ffmpeg', '-loglevel', 'warning', '-y']
            + audio_input + video_input
            + audio_codec + ['-c:v', 'copy']
            + self.output_filename.split()
        )
        self.ffmpeg = subprocess.Popen(
            command, stdin=subprocess.PIPE,
            preexec_fn=lambda: prctl.set_pdeathsig(signal.SIGKILL),
        )
        # Skip FfmpegOutput.start() which would overwrite self.ffmpeg,
        # but call its parent to set recording state
        self.recording = True


def _alsa_device_exists(device: str) -> bool:
    """Check if an ALSA device (e.g. 'hw:3,0') is available."""
    try:
        result = subprocess.run(
            ['arecord', '-D', device, '--duration=0', '--quiet'],
            capture_output=True, timeout=2,
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _pick_resolution(picam2: Picamera2, target_height: int = 720) -> tuple[int, int]:
    """Pick a resolution matching the sensor's native aspect ratio."""
    props = picam2.camera_properties
    native = props.get("PixelArraySize", (1280, 720))
    aspect = native[0] / native[1]
    width = int(round(target_height * aspect / 2) * 2)  # keep even
    res = (width, target_height)
    logger.info("Sensor %s, native %s, using %s", props.get("Model", "unknown"), native, res)
    return res


class Camera:
    def __init__(self, resolution: tuple[int, int] | None = None, framerate: int = 10):
        self.framerate = framerate
        self.picam2 = Picamera2()
        self.resolution = resolution or _pick_resolution(self.picam2)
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
        audio_device = "hw:3,0"
        if _alsa_device_exists(audio_device):
            output = AlsaFfmpegOutput(filepath, audio=True, audio_device=audio_device)
        else:
            output = FfmpegOutput(filepath)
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
