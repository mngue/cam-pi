import pytest


def test_detection_dataclass_fields():
    """Detection holds class_name, confidence, and fractional box coords."""
    from catcam.monitoring.detection import Detection

    d = Detection(class_name="person", confidence=0.87, x=0.1, y=0.2, w=0.3, h=0.4)
    assert d.class_name == "person"
    assert d.confidence == pytest.approx(0.87)
    assert d.x == pytest.approx(0.1)
    assert d.y == pytest.approx(0.2)
    assert d.w == pytest.approx(0.3)
    assert d.h == pytest.approx(0.4)


def test_subject_detector_raises_when_models_missing(tmp_path, monkeypatch):
    """SubjectDetector raises FileNotFoundError when model files are absent."""
    from catcam.monitoring import detection

    monkeypatch.setattr(detection, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(detection, "MODEL_PATH", tmp_path / "yolo11n.onnx")
    from catcam.monitoring.detection import SubjectDetector

    with pytest.raises(FileNotFoundError, match="YOLO model not found"):
        SubjectDetector()


class _FakeBackend:
    def __init__(self, name, input_size=640):
        self.name = name
        self.input_size = input_size


@pytest.fixture
def fresh_detector(monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.monitoring import detection

    monkeypatch.setattr(detection, "_detector", None)
    monkeypatch.setattr(settings_module, "get_settings", lambda: settings_module.Settings())
    return detection


def test_get_detector_falls_back_to_cpu_when_edgetpu_fails(fresh_detector, monkeypatch):
    detection = fresh_detector

    def no_delegate():
        raise ValueError("Failed to load delegate from libedgetpu.so.1")

    monkeypatch.setattr(detection, "_EdgeTpuBackend", no_delegate)
    monkeypatch.setattr(detection, "_OnnxBackend", lambda: _FakeBackend("cpu"))
    assert detection.current_backend() is None

    assert detection.get_detector().backend == "cpu"
    assert detection.current_backend() == "cpu"


def test_get_detector_prefers_edgetpu(fresh_detector, monkeypatch):
    detection = fresh_detector
    monkeypatch.setattr(detection, "_EdgeTpuBackend", lambda: _FakeBackend("edgetpu", 320))

    def onnx_must_not_load():
        raise AssertionError("CPU backend loaded despite a working Edge TPU")

    monkeypatch.setattr(detection, "_OnnxBackend", onnx_must_not_load)

    assert detection.get_detector().backend == "edgetpu"


def test_dequantize_int8_tensor():
    import numpy as np

    from catcam.monitoring.detection import _dequantize, _quantize

    details = {"dtype": np.int8, "quantization": (0.5, -10)}
    q = np.array([-10, 0, 127, -128], dtype=np.int8)

    np.testing.assert_allclose(_dequantize(q, details), [0.0, 5.0, 68.5, -59.0])
    np.testing.assert_array_equal(
        _quantize(np.array([0.0, 5.0, 1000.0, -1000.0]), details), [-10, 0, 127, -128]
    )


def _yolo_head(num_anchors, box, class_scores):
    import numpy as np

    raw = np.zeros((84, num_anchors), dtype=np.float32)
    raw[:4, 0] = box
    for class_id, score in class_scores.items():
        raw[4 + class_id, 0] = score
    return raw


def test_edgetpu_and_onnx_conventions_give_the_same_detections():
    """A 640-pixel ONNX head and a quantized, normalized 320 Edge TPU head for
    the same box must postprocess to the same Detection."""
    import numpy as np

    from catcam.monitoring import detection

    # A cat centred at (0.5, 0.25) of the frame, 0.2 wide and 0.4 tall.
    cat = 15
    onnx_raw = _yolo_head(8400, [320, 160, 128, 256], {cat: 0.9, 0: 0.2})
    from_onnx = detection._postprocess(onnx_raw, 640, 0.5)

    out_details = {"dtype": np.uint8, "quantization": (1 / 255, 0), "index": 1}
    normalized = _yolo_head(2100, [0.5, 0.25, 0.2, 0.4], {cat: 0.9, 0: 0.2})
    quantized = detection._quantize(normalized, out_details)[None, ...]

    class FakeInterpreter:
        def set_tensor(self, index, value):
            assert value.shape == (1, 320, 320, 3) and value.dtype == np.uint8

        def invoke(self):
            pass

        def get_tensor(self, index):
            return quantized.copy()

    backend = object.__new__(detection._EdgeTpuBackend)
    backend.interpreter = FakeInterpreter()
    backend._input = {"dtype": np.uint8, "quantization": (1 / 255, 0), "index": 0}
    backend._output = out_details
    backend.input_size = 320
    from_edgetpu = detection._postprocess(
        backend.run(np.zeros((320, 320, 3), dtype=np.uint8)), 320, 0.5
    )

    assert len(from_onnx) == len(from_edgetpu) == 1
    a, b = from_onnx[0], from_edgetpu[0]
    assert a.class_name == b.class_name == "cat"
    assert b.confidence == pytest.approx(a.confidence, abs=1 / 255)
    for field in ("x", "y", "w", "h"):
        assert getattr(b, field) == pytest.approx(getattr(a, field), abs=0.005)
    assert (a.x, a.y, a.w, a.h) == pytest.approx((0.4, 0.05, 0.2, 0.4))

