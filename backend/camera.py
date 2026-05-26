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

from settings import get_settings


class AlsaFfmpegOutput(FfmpegOutput):
    """FfmpegOutput that uses ALSA instead of PulseAudio for audio capture."""

    def start(self):
        audio_input = [
            "-itsoffset",
            str(self.audio_sync),
            "-f",
            "alsa",
            "-sample_rate",
            str(self.audio_samplerate),
            "-channels",
            "1",
            "-thread_queue_size",
            "1024",
            "-i",
            self.audio_device,
        ]
        video_input = [
            "-use_wallclock_as_timestamps",
            "1",
            "-thread_queue_size",
            "64",
            "-i",
            "-",
        ]
        audio_codec = ["-b:a", str(self.audio_bitrate), "-c:a", self.audio_codec]
        command = (
            ["ffmpeg", "-loglevel", "warning", "-y"]
            + audio_input
            + video_input
            + audio_codec
            + ["-c:v", "copy"]
            + self.output_filename.split()
        )
        self.ffmpeg = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            preexec_fn=lambda: prctl.set_pdeathsig(signal.SIGKILL),
        )
        # Skip FfmpegOutput.start() which would overwrite self.ffmpeg,
        # but call its parent to set recording state
        self.recording = True


def _alsa_device_exists(device: str) -> bool:
    """Check if an ALSA device (e.g. 'hw:3,0') is available.

    Uses 'arecord -l' to list devices rather than opening the device,
    since some hardware (e.g. Yeti mic) rejects default format probes.
    """
    # hw:CARD,DEV — extract card and device numbers
    try:
        parts = device.split(":")[1].split(",")
        card, dev = int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return False
    try:
        result = subprocess.run(
            ["arecord", "-l"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        # Lines look like: "card 3: Microphone [...], device 0: ..."
        for line in result.stdout.splitlines():
            if line.startswith(f"card {card}:") and f"device {dev}:" in line:
                return True
        return False
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _pick_sensor_mode(picam2: Picamera2) -> dict | None:
    """Pick the smallest sensor mode that uses the full sensor (no crop)."""
    native = picam2.camera_properties.get("PixelArraySize", None)
    if not native:
        return None
    full_area = native[0] * native[1]
    # Filter to modes whose crop covers the full sensor
    full_modes = [
        m
        for m in picam2.sensor_modes
        if m["crop_limits"][2] * m["crop_limits"][3] >= full_area
    ]
    if not full_modes:
        return None
    # Pick smallest full-sensor mode (best perf without cropping)
    return min(full_modes, key=lambda m: m["size"][0] * m["size"][1])


def _pick_resolution(
    picam2: Picamera2, sensor_mode: dict | None = None
) -> tuple[int, int]:
    """Half the sensor mode resolution for output — full FOV, low bandwidth."""
    props = picam2.camera_properties
    if sensor_mode:
        sw, sh = sensor_mode["size"]
    else:
        sw, sh = props.get("PixelArraySize", (1280, 720))
    # Halve and keep even
    w = int(sw / 2 / 2) * 2
    h = int(sh / 2 / 2) * 2
    logger.info(
        "Sensor %s, mode %sx%s, output %sx%s",
        props.get("Model", "unknown"),
        sw,
        sh,
        w,
        h,
    )
    return (w, h)


class Camera:
    def __init__(self, resolution: tuple[int, int] | None = None, framerate: int = 10):
        self.framerate = framerate
        self.picam2 = Picamera2()
        self._sensor_mode = _pick_sensor_mode(self.picam2)
        self.resolution = resolution or _pick_resolution(self.picam2, self._sensor_mode)
        self._lock = threading.Lock()
        self._frame: bytes | None = None
        self._running = False
        self._configure()

    def _configure(self):
        exposure_value = get_settings().exposure_value
        kwargs = {
            "main": {"size": self.resolution, "format": "RGB888"},
            "controls": {
                "FrameRate": self.framerate,
                "AeConstraintMode": 2,  # Shadows: expose for dark areas, not bright window
                "ExposureValue": exposure_value,
            },
            "buffer_count": 2,
        }
        if self._sensor_mode:
            kwargs["sensor"] = {"output_size": self._sensor_mode["size"]}
            logger.info("Forcing sensor mode %s", self._sensor_mode["size"])
        config = self.picam2.create_video_configuration(**kwargs)
        self.picam2.configure(config)
        logger.info("Camera configured with ExposureValue=%s", exposure_value)

    def set_exposure_value(self, value: float):
        """Apply an ExposureValue change at runtime.

        Picamera2 control updates persist across start/stop, so this is enough
        even when the camera is currently idle in MONITORING.
        """
        with self._lock:
            self.picam2.set_controls({"ExposureValue": float(value)})
        logger.info("ExposureValue set to %s", value)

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
        # Audio sync offset in seconds. Positive delays audio to match video encoder latency.
        # Increase if audio is still ahead; decrease if audio falls behind.
        audio_sync = 0.2

        encoder = H264Encoder()
        audio_device = "hw:3,0"
        if _alsa_device_exists(audio_device):
            output = AlsaFfmpegOutput(
                filepath, audio=True, audio_device=audio_device, audio_sync=audio_sync
            )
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
