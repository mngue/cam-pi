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
