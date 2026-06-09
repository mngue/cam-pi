import importlib
import sys
import types


class FakeCircularOutput2:
    def __init__(self, buffer_duration_ms):
        self.buffer_duration_ms = buffer_duration_ms
        self.opened = []
        self.closed = 0

    def open_output(self, output):
        self.opened.append(output)

    def close_output(self):
        self.closed += 1


class FakePyavOutput:
    def __init__(self, filename):
        self.filename = filename


class FakeH264Encoder:
    pass


class FakePicamera2:
    def __init__(self):
        self.camera_properties = {"PixelArraySize": (2048, 1536), "Model": "fake"}
        self.sensor_modes = []
        self.started = 0
        self.stopped = 0
        self.start_encoder_calls = []
        self.stop_encoder_calls = 0

    def create_video_configuration(self, **kwargs):
        self.config = kwargs
        return kwargs

    def configure(self, config):
        self.configured = config

    def set_controls(self, controls):
        self.controls = controls

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def start_encoder(self, encoder, output):
        self.start_encoder_calls.append((encoder, output))

    def stop_encoder(self, encoder=None):
        self.stop_encoder_calls += 1

    def capture_file(self, buffer, format):
        buffer.write(b"jpeg")


def import_camera_with_fakes(monkeypatch):
    fake_picamera2 = types.ModuleType("picamera2")
    fake_picamera2.Picamera2 = FakePicamera2

    fake_encoders = types.ModuleType("picamera2.encoders")
    fake_encoders.H264Encoder = FakeH264Encoder

    fake_outputs = types.ModuleType("picamera2.outputs")
    fake_outputs.FfmpegOutput = object
    fake_outputs.CircularOutput2 = FakeCircularOutput2
    fake_outputs.PyavOutput = FakePyavOutput

    fake_prctl = types.ModuleType("prctl")
    fake_prctl.set_pdeathsig = lambda signal: None

    monkeypatch.setitem(sys.modules, "picamera2", fake_picamera2)
    monkeypatch.setitem(sys.modules, "picamera2.encoders", fake_encoders)
    monkeypatch.setitem(sys.modules, "picamera2.outputs", fake_outputs)
    monkeypatch.setitem(sys.modules, "prctl", fake_prctl)
    sys.modules.pop("camera", None)
    return importlib.import_module("camera")


def test_start_monitoring_pipeline_starts_camera_and_circular_buffer(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()

    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    assert camera.picam2.started == 1
    assert len(camera.picam2.start_encoder_calls) == 1
    output = camera.picam2.start_encoder_calls[0][1]
    assert output.buffer_duration_ms == 5000


def test_record_with_preroll_opens_and_closes_mp4_output(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    camera.start_monitoring_pipeline(pre_roll_seconds=5)

    camera.record_with_preroll("recordings/event/video.mp4", duration=0, pre_roll_seconds=5)

    output = camera.picam2.start_encoder_calls[0][1]
    assert output.opened[0].filename == "recordings/event/video.mp4"
    assert output.closed == 1
    assert camera.picam2.stop_encoder_calls == 0


def test_zero_preroll_uses_existing_record_video(monkeypatch):
    camera_module = import_camera_with_fakes(monkeypatch)
    camera = camera_module.Camera()
    calls = []
    monkeypatch.setattr(
        camera, "record_video", lambda filepath, duration: calls.append((filepath, duration))
    )

    camera.record_with_preroll("recordings/event/video.mp4", duration=12, pre_roll_seconds=0)

    assert calls == [("recordings/event/video.mp4", 12)]
