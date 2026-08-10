import io
import logging
import threading
import time
from typing import Generator

logger = logging.getLogger(__name__)

from picamera2 import Picamera2
from picamera2.encoders import H264Encoder
from picamera2.outputs import CircularOutput2

from catcam.camera.audio import (
    AUDIO_PREROLL_ADVANCE_SECONDS,
    AudioRingBuffer,
    _advance_pcm_audio,
    resolve_audio_device,
)
from catcam.camera.hardware import (
    CameraStartError,
    _is_unregistered_encoder_stop_error,
    _pick_resolution,
    _pick_sensor_mode,
)
from catcam.camera.outputs import _create_recording_output, _finalize_mp4
from catcam.config.settings import get_settings


VIDEO_BITRATE = 6_000_000


class PreRollCleanupError(RuntimeError):
    """Raised when an existing pre-roll encoder cannot be stopped cleanly."""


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
        self._audio_buffer: AudioRingBuffer | None = None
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
                encoder = H264Encoder(
                    repeat=True,
                    iperiod=max(1, self.framerate),
                    bitrate=VIDEO_BITRATE,
                )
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
        device = resolve_audio_device()
        if device is None:
            self._stop_audio_buffer_locked()
            return
        if self._audio_buffer is None or self._audio_buffer.device != device:
            self._stop_audio_buffer_locked()
            self._audio_buffer = AudioRingBuffer(device)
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
        if self._audio_buffer is None:
            return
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
                        if self._audio_buffer is not None:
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
                        _finalize_mp4(filepath, audio_pcm)
                    except Exception:
                        logger.exception("Failed to finalize pre-roll recording %s", filepath)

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
        encoder = H264Encoder(bitrate=VIDEO_BITRATE)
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
        try:
            _finalize_mp4(filepath)
        except Exception:
            logger.exception("Failed to finalize recording %s", filepath)


# Singleton instance
_camera: Camera | None = None


def get_camera() -> Camera:
    global _camera
    if _camera is None:
        _camera = Camera()
        _camera.start()
    return _camera
