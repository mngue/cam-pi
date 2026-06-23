import io
import logging
from collections import deque
from pathlib import Path
import signal
import subprocess
import threading
import time
from typing import Callable, Generator
import wave

logger = logging.getLogger(__name__)

import prctl
from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import CircularOutput2, FfmpegOutput

from catcam.config.settings import get_settings


AUDIO_DEVICE = "hw:3,0"
AUDIO_SYNC_SECONDS = 0.2
AUDIO_PREROLL_ADVANCE_SECONDS = 1.0
AUDIO_SAMPLE_RATE = 48_000
AUDIO_CHANNELS = 1
AUDIO_SAMPLE_WIDTH_BYTES = 2
AUDIO_AVAILABLE_TTL_SECONDS = 30.0

_audio_available_lock = threading.Lock()
_audio_available_cache: tuple[float, bool] | None = None


class PreRollCleanupError(RuntimeError):
    """Raised when an existing pre-roll encoder cannot be stopped cleanly."""


class CameraStartError(RuntimeError):
    """Raised when Picamera2 cannot start for monitoring."""


def _is_unregistered_encoder_stop_error(exc: Exception) -> bool:
    if isinstance(exc, KeyError):
        return True
    message = str(exc).lower()
    return (
        "already stopped" in message
        or "not registered" in message
        or "not running" in message
        or "not started" in message
    )


class AudioRingBuffer:
    """Continuously capture raw PCM audio and keep only the most recent window."""

    def __init__(
        self,
        device: str,
        sample_rate: int = AUDIO_SAMPLE_RATE,
        channels: int = AUDIO_CHANNELS,
        sample_width_bytes: int = AUDIO_SAMPLE_WIDTH_BYTES,
    ):
        self.device = device
        self.sample_rate = sample_rate
        self.channels = channels
        self.sample_width_bytes = sample_width_bytes
        self.bytes_per_second = sample_rate * channels * sample_width_bytes
        self._chunks: deque[bytes] = deque()
        self._total_bytes = 0
        self._max_bytes = 0
        self._process: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False

    def start(self, buffer_seconds: float):
        self._max_bytes = max(1, int(buffer_seconds * self.bytes_per_second))
        if self._running:
            with self._lock:
                self._trim_locked()
            return

        command = [
            "arecord",
            "-D",
            self.device,
            "-f",
            "S16_LE",
            "-c",
            str(self.channels),
            "-r",
            str(self.sample_rate),
            "-t",
            "raw",
        ]
        self._process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            preexec_fn=lambda: prctl.set_pdeathsig(signal.SIGKILL),
        )
        self._running = True
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._process = None
        self._thread = None
        with self._lock:
            self._chunks.clear()
            self._total_bytes = 0

    def snapshot(self, seconds: float) -> bytes:
        target_bytes = max(0, int(seconds * self.bytes_per_second))
        with self._lock:
            data = b"".join(self._chunks)
        if target_bytes <= 0 or len(data) <= target_bytes:
            return data
        return data[-target_bytes:]

    def _read_loop(self):
        assert self._process is not None
        assert self._process.stdout is not None
        while self._running:
            chunk = self._process.stdout.read(4096)
            if not chunk:
                break
            with self._lock:
                self._chunks.append(chunk)
                self._total_bytes += len(chunk)
                self._trim_locked()
        self._running = False

    def _trim_locked(self):
        while self._total_bytes > self._max_bytes and self._chunks:
            chunk = self._chunks.popleft()
            self._total_bytes -= len(chunk)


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


def _cached_audio_available(now: float, probe: Callable[[str], bool]) -> bool:
    global _audio_available_cache
    with _audio_available_lock:
        if _audio_available_cache is not None:
            checked_at, available = _audio_available_cache
            if now - checked_at < AUDIO_AVAILABLE_TTL_SECONDS:
                return available
        available = probe(AUDIO_DEVICE)
        _audio_available_cache = (now, available)
        return available


def is_audio_available() -> bool:
    return _cached_audio_available(time.time(), _alsa_device_exists)


def _create_recording_output(filepath: str, include_audio: bool = True):
    if include_audio and _alsa_device_exists(AUDIO_DEVICE):
        return AlsaFfmpegOutput(
            filepath,
            audio=True,
            audio_device=AUDIO_DEVICE,
            audio_sync=AUDIO_SYNC_SECONDS,
        )
    return FfmpegOutput(filepath)


def _write_pcm_wav(filepath: Path, pcm: bytes):
    with wave.open(str(filepath), "wb") as wav:
        wav.setnchannels(AUDIO_CHANNELS)
        wav.setsampwidth(AUDIO_SAMPLE_WIDTH_BYTES)
        wav.setframerate(AUDIO_SAMPLE_RATE)
        wav.writeframes(pcm)


def _advance_pcm_audio(pcm: bytes, seconds: float) -> bytes:
    """Shift PCM audio earlier by dropping leading samples."""
    bytes_to_drop = max(0, int(seconds * AUDIO_SAMPLE_RATE * AUDIO_CHANNELS * AUDIO_SAMPLE_WIDTH_BYTES))
    if bytes_to_drop <= 0:
        return pcm
    return pcm[bytes_to_drop:]


def _mux_audio_into_mp4(filepath: str, pcm: bytes):
    if not pcm:
        return

    video_path = Path(filepath)
    audio_path = video_path.with_suffix(".audio.wav")
    muxed_path = video_path.with_suffix(".with_audio.mp4")
    try:
        _write_pcm_wav(audio_path, pcm)
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "warning",
                "-y",
                "-i",
                str(video_path),
                "-i",
                str(audio_path),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-shortest",
                str(muxed_path),
            ],
            check=True,
        )
        muxed_path.replace(video_path)
    finally:
        try:
            audio_path.unlink()
        except FileNotFoundError:
            pass
        try:
            muxed_path.unlink()
        except FileNotFoundError:
            pass


def _pick_sensor_mode(picam2: Picamera2) -> dict | None:
    """Pick the smallest sensor mode that uses the full sensor (no crop)."""
    native = picam2.camera_properties.get("PixelArraySize", None)
    if not native:
        return None
    full_area = native[0] * native[1]
    # Filter to modes whose crop covers the full sensor
    full_modes = [m for m in picam2.sensor_modes if m["crop_limits"][2] * m["crop_limits"][3] >= full_area]
    if not full_modes:
        return None
    # Pick smallest full-sensor mode (best perf without cropping)
    return min(full_modes, key=lambda m: m["size"][0] * m["size"][1])


def _pick_resolution(picam2: Picamera2, sensor_mode: dict | None = None) -> tuple[int, int]:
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
    def __init__(self, resolution: tuple[int, int] | None = None, framerate: int = 20):
        self.framerate = framerate
        self.picam2 = Picamera2()
        self._sensor_mode = _pick_sensor_mode(self.picam2)
        self.resolution = resolution or _pick_resolution(self.picam2, self._sensor_mode)
        self._lock = threading.Lock()
        self._frame: bytes | None = None
        self._running = False
        self._monitoring_encoder: H264Encoder | None = None
        self._monitoring_output: CircularOutput2 | None = None
        self._monitoring_pre_roll_seconds = 0
        self._audio_buffer = AudioRingBuffer(AUDIO_DEVICE)
        self._monitoring_lifecycle_lock = threading.Lock()
        self._configure()

    def _configure(self):
        exposure_value = get_settings().exposure_value
        kwargs = {
            "main": {"size": self.resolution, "format": "YUV420"},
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
        self.stop_monitoring_pipeline(stop_camera=True)

    def capture_frame(self) -> bytes:
        """Capture a single JPEG frame."""
        buffer = io.BytesIO()
        with self._lock:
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
            with self._lock:
                self.picam2.capture_file(buffer, format="jpeg")
                frame = buffer.getvalue()
            yield frame
            elapsed = time.time() - start
            if elapsed < interval:
                time.sleep(interval - elapsed)

    def start_monitoring_pipeline(self, pre_roll_seconds: int = 5):
        """Keep the camera running and maintain a circular encoded pre-roll buffer."""
        pre_roll_seconds = max(0, int(pre_roll_seconds))
        with self._monitoring_lifecycle_lock:
            self._start_monitoring_pipeline_locked(pre_roll_seconds)

    def _start_monitoring_pipeline_locked(self, pre_roll_seconds: int):
        """Start or reconfigure monitoring while the lifecycle lock is held."""
        with self._lock:
            if not self._running:
                try:
                    self.picam2.start()
                except Exception as exc:
                    self._running = False
                    raise CameraStartError(str(exc)) from exc
                else:
                    self._running = True

            if pre_roll_seconds <= 0:
                self._stop_monitoring_resources_locked()
                return

            if (
                self._monitoring_encoder is not None
                and self._monitoring_output is not None
                and self._monitoring_pre_roll_seconds == pre_roll_seconds
            ):
                self._start_audio_buffer_locked(pre_roll_seconds)
                return

            self._stop_monitoring_resources_locked()

            encoder = None
            try:
                encoder = H264Encoder(repeat=True, iperiod=max(1, self.framerate))
                output = CircularOutput2(buffer_duration_ms=pre_roll_seconds * 1000)
                self.picam2.start_recording(encoder, output)
                self._start_audio_buffer_locked(pre_roll_seconds)
            except Exception:
                self._monitoring_encoder = None
                self._monitoring_output = None
                self._monitoring_pre_roll_seconds = 0
                self._stop_audio_buffer_locked()
                if encoder is not None:
                    try:
                        self.picam2.stop_recording()
                    except Exception as exc:
                        if not _is_unregistered_encoder_stop_error(exc):
                            raise PreRollCleanupError(str(exc)) from exc
                raise

            self._monitoring_encoder = encoder
            self._monitoring_output = output
            self._monitoring_pre_roll_seconds = pre_roll_seconds

    def _start_audio_buffer_locked(self, pre_roll_seconds: int):
        if not _alsa_device_exists(AUDIO_DEVICE):
            self._stop_audio_buffer_locked()
            return
        try:
            self._audio_buffer.start(
                pre_roll_seconds
                + get_settings().recording_duration
                + AUDIO_PREROLL_ADVANCE_SECONDS
                + 2
            )
        except Exception:
            logger.exception("Audio pre-roll buffer failed to start")
            self._stop_audio_buffer_locked()

    def _stop_audio_buffer_locked(self):
        try:
            self._audio_buffer.stop()
        except Exception:
            logger.exception("Audio pre-roll buffer failed to stop")

    def stop_monitoring_pipeline(self, stop_camera: bool = True):
        """Stop circular pre-roll resources, and optionally stop the camera."""
        with self._monitoring_lifecycle_lock:
            cleanup_error = None
            with self._lock:
                try:
                    self._stop_monitoring_resources_locked()
                except Exception as exc:
                    cleanup_error = exc

                if stop_camera and self._running:
                    try:
                        self.picam2.stop()
                    finally:
                        self._running = False

            if cleanup_error is not None:
                raise cleanup_error

    def _stop_monitoring_resources_locked(self):
        """Stop circular pre-roll resources while self._lock is held."""
        try:
            if self._monitoring_encoder is not None:
                self.picam2.stop_recording()
        except Exception as exc:
            raise PreRollCleanupError(str(exc)) from exc
        finally:
            self._stop_audio_buffer_locked()
            self._monitoring_encoder = None
            self._monitoring_output = None
            self._monitoring_pre_roll_seconds = 0

    def _stop_monitoring_resources_for_recording_error(self):
        """Stop pre-roll resources while the lifecycle lock is already held."""
        with self._lock:
            self._stop_monitoring_resources_locked()

    def capture_detection_frame(self) -> bytes:
        """Capture a JPEG frame from the running camera for motion detection."""
        self.start()
        return self.capture_frame()

    def record_with_preroll(
        self,
        filepath: str,
        duration: float,
        pre_roll_seconds: int = 5,
    ):
        """Record an MP4 containing circular pre-roll plus the post-trigger duration."""
        if pre_roll_seconds <= 0:
            with self._monitoring_lifecycle_lock:
                with self._lock:
                    self._stop_monitoring_resources_locked()
                self._record_video_unlocked(filepath, duration)
            return

        with self._monitoring_lifecycle_lock:
            fallback_to_record_video = False
            try:
                self._start_monitoring_pipeline_locked(pre_roll_seconds)
            except CameraStartError:
                logger.exception("Camera startup failed; not falling back to normal recording")
                raise
            except PreRollCleanupError:
                logger.exception("Pre-roll cleanup failed; not falling back to normal recording")
                raise
            except Exception:
                logger.exception("Pre-roll startup failed; falling back to normal recording")
                self._record_video_unlocked(filepath, duration)
                return

            with self._lock:
                output = self._monitoring_output

            if output is None:
                logger.warning("Pre-roll output unavailable; falling back to normal recording")
                fallback_to_record_video = True
            else:
                try:
                    recording_error = None
                    file_output = _create_recording_output(filepath, include_audio=False)
                except Exception:
                    logger.exception("Pre-roll output setup failed; falling back to normal recording")
                    self._stop_monitoring_resources_for_recording_error()
                    fallback_to_record_video = True
                else:
                    circular_owns_output = False
                    audio_pcm = b""
                    try:
                        output.open_output(file_output)
                        circular_owns_output = True
                        time.sleep(duration)
                        audio_pcm = self._audio_buffer.snapshot(
                            pre_roll_seconds + duration + AUDIO_PREROLL_ADVANCE_SECONDS
                        )
                        audio_pcm = _advance_pcm_audio(audio_pcm, AUDIO_PREROLL_ADVANCE_SECONDS)
                    except Exception as exc:
                        logger.exception("Pre-roll recording failed")
                        recording_error = exc
                        if not circular_owns_output:
                            stop_file_output = getattr(file_output, "stop", None)
                            if callable(stop_file_output):
                                try:
                                    stop_file_output()
                                except Exception:
                                    logger.exception(
                                        "Failed to stop unowned pre-roll output for %s",
                                        filepath,
                                    )
                    finally:
                        try:
                            output.close_output()
                        except Exception as exc:
                            logger.exception("Failed to close pre-roll output for %s", filepath)
                            if recording_error is None:
                                recording_error = exc
                    if recording_error is not None:
                        raise recording_error
                    try:
                        _mux_audio_into_mp4(filepath, audio_pcm)
                    except Exception:
                        logger.exception("Failed to mux pre-roll audio into %s", filepath)

            if fallback_to_record_video:
                self._record_video_unlocked(filepath, duration)

    def record_video(self, filepath: str, duration: float = 30.0):
        """Record H264 video to MP4 file."""
        with self._monitoring_lifecycle_lock:
            with self._lock:
                self._stop_monitoring_resources_locked()
            self._record_video_unlocked(filepath, duration)

    def _record_video_unlocked(self, filepath: str, duration: float = 30.0):
        """Record H264 video to MP4 file."""
        encoder = H264Encoder()
        output = _create_recording_output(filepath)
        try:
            self.picam2.start_encoder(encoder, output)
        except Exception:
            try:
                self.picam2.stop_encoder(encoder)
            except Exception as exc:
                if not _is_unregistered_encoder_stop_error(exc):
                    raise PreRollCleanupError(str(exc)) from exc
            raise
        try:
            time.sleep(duration)
        finally:
            self.picam2.stop_encoder(encoder)


# Singleton instance
_camera: Camera | None = None


def get_camera() -> Camera:
    global _camera
    if _camera is None:
        _camera = Camera()
        _camera.start()
    return _camera
