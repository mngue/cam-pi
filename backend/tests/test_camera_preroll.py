import importlib
import sys
import threading
import types

import pytest


class FakeCircularOutput2:
    block_open_event = None
    entered_open_event = None
    open_output_error = None
    open_output_start_then_error = None
    close_output_error = None

    def __init__(self, buffer_duration_ms):
        self.buffer_duration_ms = buffer_duration_ms
        self.opened = []
        self.closed = 0

    def open_output(self, output):
        self.opened.append(output)
        if self.open_output_start_then_error is not None:
            output.start()
            raise self.open_output_start_then_error
        if self.open_output_error is not None:
            raise self.open_output_error
        if self.entered_open_event is not None:
            self.entered_open_event.set()
        if self.block_open_event is not None:
            self.block_open_event.wait(timeout=2)

    def close_output(self):
        self.closed += 1
        if self.close_output_error is not None:
            raise self.close_output_error


class FakeFfmpegOutput:
    def __init__(self, filename, **kwargs):
        self.filename = filename
        self.kwargs = kwargs
        self.audio = kwargs.get("audio", False)
        self.audio_device = kwargs.get("audio_device")
        self.audio_sync = kwargs.get("audio_sync", 0)
        self.audio_samplerate = kwargs.get("audio_samplerate", 48000)
        self.audio_bitrate = kwargs.get("audio_bitrate", 128000)
        self.audio_codec = kwargs.get("audio_codec", "aac")
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


class FakeAudioRingBuffer:
    instances = []

    def __init__(self, device):
        self.device = device
        self.started = []
        self.stopped = 0
        self.snapshots = []
        self.snapshot_bytes = b"p" * 100
        FakeAudioRingBuffer.instances.append(self)

    def start(self, buffer_seconds):
        self.started.append(buffer_seconds)

    def stop(self):
        self.stopped += 1

    def snapshot(self, seconds):
        self.snapshots.append(seconds)
        if not self.started:
            return b""
        return self.snapshot_bytes


class FakeH264Encoder:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class FakePicamera2:
    fail_start_camera = False
    fail_start_encoder = False
    fail_start_encoder_after_registering = False
    fail_stop_encoder_for = None
    fail_stop_encoder_for_last_started = False
    fail_stop_unregistered_encoder = False
    unregistered_stop_exception = None
    fail_stop_camera = False

    def __init__(self):
        self.camera_properties = {"PixelArraySize": (2048, 1536), "Model": "fake"}
        self.sensor_modes = []
        self.started = 0
        self.stopped = 0
        self.start_encoder_calls = []
        self.start_recording_calls = []
        self.stop_encoder_calls = 0
        self.stop_recording_calls = 0
        self.stopped_encoders = []

    def create_video_configuration(self, **kwargs):
        self.config = kwargs
        return kwargs

    def configure(self, config):
        self.configured = config

    def set_controls(self, controls):
        self.controls = controls

    def start(self):
        self.started += 1
        if self.fail_start_camera:
            raise RuntimeError("start camera failed")

    def stop(self):
        self.stopped += 1
        if self.fail_stop_camera:
            raise RuntimeError("stop camera failed")

    def start_encoder(self, encoder, output):
        if self.fail_start_encoder:
            raise RuntimeError("start encoder failed")
        self.start_encoder_calls.append((encoder, output))
        if self.fail_start_encoder_after_registering:
            raise RuntimeError("start encoder partial failure")

    def start_recording(self, encoder, output):
        if self.fail_start_encoder:
            raise RuntimeError("start encoder failed")
        self.start_encoder_calls.append((encoder, output))
        self.start_recording_calls.append((encoder, output))
        if self.fail_start_encoder_after_registering:
            raise RuntimeError("start encoder partial failure")

    def stop_encoder(self, encoder=None):
        self.stop_encoder_calls += 1
        self.stopped_encoders.append(encoder)
        if (
            self.fail_stop_unregistered_encoder
            and encoder is not None
            and all(encoder is not call[0] for call in self.start_encoder_calls)
        ):
            if self.unregistered_stop_exception is not None:
                raise self.unregistered_stop_exception
            raise RuntimeError("encoder not registered")
        if self.fail_stop_encoder_for is not None and encoder is self.fail_stop_encoder_for:
            raise RuntimeError("stop encoder failed")
        if (
            self.fail_stop_encoder_for_last_started
            and self.start_encoder_calls
            and encoder is self.start_encoder_calls[-1][0]
        ):
            raise RuntimeError("stop partial encoder failed")

    def stop_recording(self):
        self.stop_recording_calls += 1
        encoder = self.start_recording_calls[-1][0] if self.start_recording_calls else None
        self.stop_encoder(encoder)

    def capture_file(self, buffer, format):
        buffer.write(b"jpeg")


def import_camera_with_fakes(monkeypatch):
    FakeAudioRingBuffer.instances = []
    FakeCircularOutput2.block_open_event = None
    FakeCircularOutput2.entered_open_event = None
    FakeCircularOutput2.open_output_error = None
    FakeCircularOutput2.open_output_start_then_error = None
    FakeCircularOutput2.close_output_error = None
    FakePicamera2.fail_start_camera = False
    FakePicamera2.fail_start_encoder = False
    FakePicamera2.fail_start_encoder_after_registering = False
    FakePicamera2.fail_stop_encoder_for = None
    FakePicamera2.fail_stop_encoder_for_last_started = False
    FakePicamera2.fail_stop_unregistered_encoder = False
    FakePicamera2.unregistered_stop_exception = None
    FakePicamera2.fail_stop_camera = False

    fake_picamera2 = types.ModuleType("picamera2")
    fake_picamera2.Picamera2 = FakePicamera2

    fake_encoders = types.ModuleType("picamera2.encoders")
    fake_encoders.H264Encoder = FakeH264Encoder

    fake_outputs = types.ModuleType("picamera2.outputs")
    fake_outputs.FfmpegOutput = FakeFfmpegOutput
    fake_outputs.CircularOutput2 = FakeCircularOutput2

    fake_prctl = types.ModuleType("prctl")
    fake_prctl.set_pdeathsig = lambda signal: None

    monkeypatch.setitem(sys.modules, "picamera2", fake_picamera2)
    monkeypatch.setitem(sys.modules, "picamera2.encoders", fake_encoders)
    monkeypatch.setitem(sys.modules, "picamera2.outputs", fake_outputs)
    monkeypatch.setitem(sys.modules, "prctl", fake_prctl)
    for module_name in (
        "catcam.camera.service",
        "catcam.camera.outputs",
        "catcam.camera.audio",
        "catcam.camera.hardware",
        "catcam.camera",
    ):
        sys.modules.pop(module_name, None)
    camera_module = importlib.import_module("catcam.camera.service")
    audio_module = importlib.import_module("catcam.camera.audio")
    outputs_module = importlib.import_module("catcam.camera.outputs")
    monkeypatch.setattr(camera_module, "AudioRingBuffer", FakeAudioRingBuffer)
    monkeypatch.setattr(audio_module, "AUDIO_SAMPLE_RATE", 10)
    monkeypatch.setattr(audio_module, "AUDIO_SAMPLE_WIDTH_BYTES", 1)
    monkeypatch.setattr(camera_module, "resolve_audio_device", lambda: None)
    monkeypatch.setattr(outputs_module, "resolve_audio_device", lambda: None)
    return camera_module


class RecordingLock:
    def __init__(self):
        self.locked = False

    def __enter__(self):
        self.locked = True

    def __exit__(self, exc_type, exc, traceback):
        self.locked = False


def test_start_monitoring_pipeline_starts_camera_and_circular_buffer(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    assert camera.picam2.started == 1
    assert len(camera.picam2.start_encoder_calls) == 1
    assert len(camera.picam2.start_recording_calls) == 1
    encoder = camera.picam2.start_encoder_calls[0][0]
    output = camera.picam2.start_encoder_calls[0][1]
    assert encoder.kwargs == {"repeat": True, "iperiod": 20, "bitrate": camera_module.VIDEO_BITRATE}
    assert output.buffer_duration_ms == 5000


def test_video_configuration_defaults_to_20_fps(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()

    assert camera.picam2.configured["controls"]["FrameRate"] == 20


def test_video_configuration_uses_yuv_for_encoder_compatibility(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()

    assert camera.picam2.configured["main"]["format"] == "YUV420"


def test_video_configuration_uses_full_selected_sensor_mode_resolution(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    full_mode = {"size": (1640, 1232), "crop_limits": (0, 0, 3280, 2464)}
    cropped_mode = {"size": (640, 480), "crop_limits": (1000, 752, 1280, 960)}

    def init_imx219(self):
        self.camera_properties = {"PixelArraySize": (3280, 2464), "Model": "imx219"}
        self.sensor_modes = [cropped_mode, full_mode]
        self.started = 0
        self.stopped = 0
        self.start_encoder_calls = []
        self.start_recording_calls = []
        self.stop_encoder_calls = 0
        self.stop_recording_calls = 0
        self.stopped_encoders = []

    monkeypatch.setattr(FakePicamera2, "__init__", init_imx219)

    camera = camera_module.Camera()

    assert camera.picam2.configured["main"]["size"] == (1640, 1232)
    assert camera.picam2.configured["sensor"]["output_size"] == (1640, 1232)


def test_video_configuration_caps_large_full_fov_sensor_mode_for_live_view(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    cropped_mode = {"size": (1536, 864), "crop_limits": (768, 432, 3072, 1728)}
    full_mode = {"size": (2304, 1296), "crop_limits": (0, 0, 4608, 2592)}
    native_mode = {"size": (4608, 2592), "crop_limits": (0, 0, 4608, 2592)}

    def init_imx708(self):
        self.camera_properties = {"PixelArraySize": (4608, 2592), "Model": "imx708"}
        self.sensor_modes = [cropped_mode, full_mode, native_mode]
        self.started = 0
        self.stopped = 0
        self.start_encoder_calls = []
        self.start_recording_calls = []
        self.stop_encoder_calls = 0
        self.stop_recording_calls = 0
        self.stopped_encoders = []

    monkeypatch.setattr(FakePicamera2, "__init__", init_imx708)

    camera = camera_module.Camera()

    assert camera.picam2.configured["main"]["size"] == (1920, 1080)
    assert camera.picam2.configured["sensor"]["output_size"] == (2304, 1296)


def test_monitoring_pipeline_sets_keyframe_interval_from_framerate(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera(framerate=3)

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    encoder = camera.picam2.start_encoder_calls[0][0]
    assert encoder.kwargs == {"repeat": True, "iperiod": 3, "bitrate": camera_module.VIDEO_BITRATE}


def test_monitoring_pipeline_sets_balanced_recording_bitrate(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    encoder = camera.picam2.start_encoder_calls[0][0]
    assert encoder.kwargs["bitrate"] == 6_000_000


def test_monitoring_pipeline_does_not_enable_audio_when_alsa_device_exists(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    monkeypatch.setattr(camera_module, "resolve_audio_device", lambda: "hw:1,0")
    camera = camera_module.Camera()

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    encoder = camera.picam2.start_encoder_calls[0][0]
    assert not hasattr(encoder, "audio")
    assert not hasattr(encoder, "audio_input")
    assert not hasattr(encoder, "audio_sync")


def test_capture_paths_serialize_picamera_capture(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    capture_lock = RecordingLock()
    camera._lock = capture_lock
    locked_states = []

    def capture_file(buffer, format):
        locked_states.append(capture_lock.locked)
        buffer.write(b"jpeg")

    monkeypatch.setattr(camera.picam2, "capture_file", capture_file)

    assert camera.capture_frame() == b"jpeg"

    camera._running = True
    stream = camera.stream_frames(timeout=1)
    assert next(stream) == b"jpeg"

    assert locked_states == [True, True]


def test_record_with_preroll_opens_and_closes_mp4_output(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    monkeypatch.setattr(camera_module.time, "sleep", lambda duration: None)

    camera.record_with_preroll("recordings/event/video.mp4", duration=0, pre_roll_seconds=5)

    output = camera.picam2.start_encoder_calls[0][1]
    assert output.opened[0].filename == "recordings/event/video.mp4"
    assert output.closed == 1
    assert camera.picam2.stop_encoder_calls == 0


def test_zero_preroll_uses_normal_recording_helper(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=0)

    assert calls == [("recordings/event/video.mp4", 12)]


def test_zero_preroll_stops_monitoring_pipeline_before_record_video(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    encoder = camera._monitoring_encoder
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=0)

    assert camera.picam2.stopped_encoders == [encoder]
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0
    assert calls == [("recordings/event/video.mp4", 12)]


def test_stop_clears_monitoring_state_so_next_start_restarts_encoder(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    first_encoder = camera._monitoring_encoder
    first_output = camera._monitoring_output

    camera.stop()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    assert camera.picam2.stopped_encoders == [first_encoder]
    assert len(camera.picam2.start_encoder_calls) == 2
    assert camera.picam2.start_encoder_calls[1][0] is not first_encoder
    assert camera.picam2.start_encoder_calls[1][1] is not first_output
    assert camera.picam2.started == 2
    assert camera.picam2.stopped == 1


def test_stop_monitoring_pipeline_waits_for_active_preroll_recording(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    output = camera._monitoring_output
    FakeCircularOutput2.entered_open_event = threading.Event()
    FakeCircularOutput2.block_open_event = threading.Event()
    monkeypatch.setattr(camera_module.time, "sleep", lambda duration: None)

    recording_thread = threading.Thread(
        target=camera.record_with_preroll,
        args=("recordings/event/video.mp4",),
        kwargs={"duration": 0, "pre_roll_seconds": 5},
    )
    recording_thread.start()
    assert FakeCircularOutput2.entered_open_event.wait(timeout=2)

    stop_thread = threading.Thread(
        target=camera.stop_monitoring_pipeline,
        kwargs={"stop_camera": False},
    )
    stop_thread.start()
    stop_thread.join(timeout=0.05)

    assert stop_thread.is_alive()
    assert camera._monitoring_output is output

    FakeCircularOutput2.block_open_event.set()
    recording_thread.join(timeout=2)
    stop_thread.join(timeout=2)

    assert not recording_thread.is_alive()
    assert not stop_thread.is_alive()
    assert camera._monitoring_output is None
    assert output.closed == 1


def test_stop_monitoring_pipeline_waits_for_zero_preroll_fallback_recording(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    started_recording = threading.Event()
    finish_recording = threading.Event()

    def fake_record_video(filepath, duration):
        started_recording.set()
        finish_recording.wait(timeout=2)

    monkeypatch.setattr(camera, "_record_video_unlocked", fake_record_video)

    recording_thread = threading.Thread(
        target=camera.record_with_preroll,
        args=("recordings/event/video.mp4",),
        kwargs={"duration": 12, "pre_roll_seconds": 0},
    )
    recording_thread.start()
    assert started_recording.wait(timeout=2)

    stop_thread = threading.Thread(
        target=camera.stop_monitoring_pipeline,
        kwargs={"stop_camera": False},
    )
    stop_thread.start()
    stop_thread.join(timeout=0.05)

    assert stop_thread.is_alive()

    finish_recording.set()
    recording_thread.join(timeout=2)
    stop_thread.join(timeout=2)

    assert not recording_thread.is_alive()
    assert not stop_thread.is_alive()


def test_preroll_camera_start_failure_raises_without_record_video_fallback(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_camera = True
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    with pytest.raises(RuntimeError, match="start camera failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=12,
            pre_roll_seconds=5,
        )

    assert calls == []
    assert camera._running is False
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_preroll_start_failure_clears_state_and_falls_back_to_record_video(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_encoder = True
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=5)

    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0
    assert calls == [("recordings/event/video.mp4", 12)]


def test_start_monitoring_pipeline_zero_clears_existing_monitoring_encoder(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    encoder = camera._monitoring_encoder

    camera.start_monitoring_pipeline(pre_roll_seconds=0)

    assert camera.picam2.stopped_encoders == [encoder]
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_record_video_clears_monitoring_state_before_direct_recording(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    monitoring_encoder = camera._monitoring_encoder
    monitoring_output = camera._monitoring_output

    camera.record_video("recordings/event/video.mp4", duration=0)

    assert camera.picam2.stopped_encoders[0] is monitoring_encoder
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    assert len(camera.picam2.start_encoder_calls) == 3
    assert camera.picam2.start_encoder_calls[2][0] is not monitoring_encoder
    assert camera.picam2.start_encoder_calls[2][1] is not monitoring_output


def test_record_video_sets_balanced_recording_bitrate(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    monkeypatch.setattr(camera_module.time, "sleep", lambda duration: None)

    camera.record_video("recordings/event/video.mp4", duration=0)

    encoder = camera.picam2.start_encoder_calls[0][0]
    assert encoder.kwargs["bitrate"] == 6_000_000


def test_stop_monitoring_resources_clears_state_if_stop_encoder_raises(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakePicamera2.fail_stop_encoder_for = camera._monitoring_encoder

    with pytest.raises(camera_module.PreRollCleanupError, match="stop encoder failed"):
        camera.stop_monitoring_pipeline(stop_camera=False)

    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_stop_monitoring_pipeline_stops_camera_if_stop_encoder_raises(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakePicamera2.fail_stop_encoder_for = camera._monitoring_encoder

    with pytest.raises(camera_module.PreRollCleanupError, match="stop encoder failed"):
        camera.stop_monitoring_pipeline(stop_camera=True)

    assert camera.picam2.stopped == 1
    assert camera._running is False
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_preroll_reconfigure_stop_failure_does_not_fallback_to_record_video(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakePicamera2.fail_stop_encoder_for = camera._monitoring_encoder
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    with pytest.raises(camera_module.PreRollCleanupError, match="stop encoder failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=12,
            pre_roll_seconds=10,
        )

    assert calls == []
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_record_video_stops_encoder_if_recording_sleep_raises(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    monkeypatch.setattr(
        camera_module.time,
        "sleep",
        lambda duration: (_ for _ in ()).throw(RuntimeError("sleep failed")),
    )

    with pytest.raises(RuntimeError, match="sleep failed"):
        camera.record_video("recordings/event/video.mp4", duration=12)

    direct_encoder = camera.picam2.start_encoder_calls[0][0]
    assert camera.picam2.stopped_encoders == [direct_encoder]


def test_preroll_partial_start_failure_cleans_local_encoder_then_falls_back(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_encoder_after_registering = True
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=5)

    partial_encoder = camera.picam2.start_encoder_calls[0][0]
    assert camera.picam2.stopped_encoders == [partial_encoder]
    assert calls == [("recordings/event/video.mp4", 12)]
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_preroll_partial_start_cleanup_failure_does_not_fallback(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_encoder_after_registering = True
    FakePicamera2.fail_stop_encoder_for_last_started = True
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    with pytest.raises(camera_module.PreRollCleanupError, match="stop partial encoder failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=12,
            pre_roll_seconds=5,
        )

    assert calls == []
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_stop_monitoring_pipeline_clears_running_if_camera_stop_raises(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakePicamera2.fail_stop_camera = True

    with pytest.raises(RuntimeError, match="stop camera failed"):
        camera.stop_monitoring_pipeline(stop_camera=True)

    assert camera.picam2.stopped == 1
    assert camera._running is False


def test_preroll_clean_start_failure_tolerates_unregistered_cleanup_error(
    monkeypatch,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_encoder = True
    FakePicamera2.fail_stop_unregistered_encoder = True
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=5)

    assert camera.picam2.start_encoder_calls == []
    assert len(camera.picam2.stopped_encoders) == 1
    assert calls == [("recordings/event/video.mp4", 12)]
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


@pytest.mark.parametrize(
    "stop_exception",
    [
        RuntimeError("Encoder already stopped"),
        RuntimeError("Encoder not running"),
        RuntimeError("Encoder not started"),
        KeyError("missing encoder"),
    ],
)
def test_preroll_clean_start_failure_tolerates_other_unregistered_cleanup_errors(
    monkeypatch,
    stop_exception,
):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_encoder = True
    FakePicamera2.fail_stop_unregistered_encoder = True
    FakePicamera2.unregistered_stop_exception = stop_exception
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=5)

    assert calls == [("recordings/event/video.mp4", 12)]
    assert camera._monitoring_encoder is None
    assert camera._monitoring_output is None
    assert camera._monitoring_pre_roll_seconds == 0


def test_preroll_recording_uses_ffmpeg_output_for_mp4(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    monkeypatch.setattr(camera_module.time, "sleep", lambda duration: None)
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll(
        "recordings/event/video.mp4",
        duration=0,
        pre_roll_seconds=5,
    )

    output = camera.picam2.start_encoder_calls[0][1]
    file_output = output.opened[0]
    assert isinstance(file_output, FakeFfmpegOutput)
    assert file_output.filename == "recordings/event/video.mp4"
    assert output.closed == 1
    assert calls == []


def test_create_recording_output_uses_fresh_audio_probe(monkeypatch):
    import_camera_with_fakes(monkeypatch)
    outputs_module = importlib.import_module("catcam.camera.outputs")
    calls = []

    monkeypatch.setattr(
        outputs_module,
        "resolve_audio_device",
        lambda: calls.append("probed") or "hw:1,0",
        raising=False,
    )

    output = outputs_module._create_recording_output("recordings/event/video.mp4")

    assert isinstance(output, outputs_module.AlsaFfmpegOutput)
    assert calls == ["probed"]
    assert output.kwargs["audio_device"] == "hw:1,0"


def test_preroll_recording_muxes_matching_audio_buffer_when_available(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    monkeypatch.setattr(camera_module, "resolve_audio_device", lambda: "hw:1,0")
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    monkeypatch.setattr(camera_module.time, "sleep", lambda duration: None)
    muxes = []
    monkeypatch.setattr(
        camera_module,
        "_finalize_mp4",
        lambda filepath, pcm: muxes.append((filepath, pcm)),
    )

    camera.record_with_preroll(
        "recordings/event/video.mp4",
        duration=12,
        pre_roll_seconds=5,
    )

    output = camera.picam2.start_encoder_calls[0][1]
    file_output = output.opened[0]
    assert isinstance(file_output, FakeFfmpegOutput)
    outputs_module = importlib.import_module("catcam.camera.outputs")
    assert not isinstance(file_output, outputs_module.AlsaFfmpegOutput)
    assert file_output.kwargs == {}
    assert camera._audio_buffer.started == [38, 38]
    assert camera._audio_buffer.snapshots == [18]
    assert muxes == [("recordings/event/video.mp4", b"p" * 90)]


def test_preroll_open_output_error_raises_without_fallback(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakeCircularOutput2.open_output_error = RuntimeError("open output failed")
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    with pytest.raises(RuntimeError, match="open output failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=0,
            pre_roll_seconds=5,
        )

    output = camera.picam2.start_encoder_calls[0][1]
    assert len(output.opened) == 1
    assert output.closed == 1
    assert calls == []


def test_preroll_sleep_error_after_open_closes_and_raises_without_fallback(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )
    monkeypatch.setattr(
        camera_module.time,
        "sleep",
        lambda duration: (_ for _ in ()).throw(RuntimeError("recording sleep failed")),
    )

    with pytest.raises(RuntimeError, match="recording sleep failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=12,
            pre_roll_seconds=5,
        )

    output = camera.picam2.start_encoder_calls[0][1]
    assert len(output.opened) == 1
    assert output.closed == 1
    assert calls == []


def test_preroll_close_output_error_after_open_raises_without_fallback(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakeCircularOutput2.close_output_error = RuntimeError("close output failed")
    monkeypatch.setattr(camera_module.time, "sleep", lambda duration: None)
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    with pytest.raises(RuntimeError, match="close output failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=0,
            pre_roll_seconds=5,
        )

    output = camera.picam2.start_encoder_calls[0][1]
    assert len(output.opened) == 1
    assert output.closed == 1
    assert calls == []


def test_successful_preroll_recording_waits_for_post_trigger_duration(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    sleeps = []
    calls = []
    monkeypatch.setattr(
        camera_module.time,
        "sleep",
        lambda duration: sleeps.append(duration),
    )
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    camera.record_with_preroll(
        "recordings/event/video.mp4",
        duration=30,
        pre_roll_seconds=5,
    )

    output = camera.picam2.start_encoder_calls[0][1]
    assert sleeps == [30]
    assert output.closed == 1
    assert calls == []


def test_preroll_partial_open_failure_stops_started_output_without_fallback(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)
    FakeCircularOutput2.open_output_start_then_error = RuntimeError(
        "circular ownership failed"
    )
    calls = []
    monkeypatch.setattr(
        camera,
        "_record_video_unlocked",
        lambda filepath, duration: calls.append((filepath, duration)),
    )

    with pytest.raises(RuntimeError, match="circular ownership failed"):
        camera.record_with_preroll(
            "recordings/event/video.mp4",
            duration=0,
            pre_roll_seconds=5,
        )

    output = camera.picam2.start_encoder_calls[0][1]
    file_output = output.opened[0]
    assert file_output.started == 1
    assert file_output.stopped == 1
    assert calls == []


def test_record_video_partial_start_failure_attempts_direct_encoder_cleanup(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    FakePicamera2.fail_start_encoder_after_registering = True

    with pytest.raises(RuntimeError, match="start encoder partial failure"):
        camera.record_video("recordings/event/video.mp4", duration=0)

    direct_encoder = camera.picam2.start_encoder_calls[0][0]
    assert camera.picam2.stopped_encoders == [direct_encoder]
