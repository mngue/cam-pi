import cv2
import numpy as np
import pytest

from tests.helpers import isolated_config


def _jpeg(img: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", img)[1].tobytes()


def _frames_with_square(x: int, y: int, size: int = 80):
    """A black frame and the same frame with a white square at (x, y), 640x480."""
    before = np.zeros((480, 640), np.uint8)
    after = before.copy()
    after[y : y + size, x : x + size] = 255
    return _jpeg(before), _jpeg(after)


def test_motion_inside_ignore_zone_is_not_detected():
    from catcam.monitoring.motion import MotionDetector

    before, after = _frames_with_square(20, 20)
    detector = MotionDetector()
    left_half = [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}]

    assert detector.detect(before, after) is True
    assert detector.detect(before, after, ignore_zones=left_half) is False


def test_motion_outside_ignore_zone_is_still_detected():
    from catcam.monitoring.motion import MotionDetector

    before, after = _frames_with_square(500, 300)
    left_half = [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}]

    assert MotionDetector().detect(before, after, ignore_zones=left_half) is True


def test_motion_inside_zone_does_not_bleed_past_its_edge():
    """The blur must not smear an in-zone change into the watched area."""
    from catcam.monitoring.motion import MotionDetector

    before = np.zeros((480, 640), np.uint8)
    after = before.copy()
    after[:, 240:316] = 255  # full-height bar ending 4px inside the zone edge
    left_half = [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}]

    assert MotionDetector().detect(_jpeg(before), _jpeg(after), ignore_zones=left_half) is False


def test_ignore_mask_is_rebuilt_when_zones_change():
    from catcam.monitoring.motion import MotionDetector

    before, after = _frames_with_square(20, 20)
    detector = MotionDetector()

    assert detector.detect(before, after, ignore_zones=[{"x": 0, "y": 0, "w": 0.5, "h": 1}]) is False
    assert detector.detect(before, after, ignore_zones=[{"x": 0.5, "y": 0, "w": 0.5, "h": 1}]) is True
    assert detector.detect(before, after, ignore_zones=[]) is True


def test_build_ignore_mask_without_zones_is_none():
    from catcam.monitoring.motion import build_ignore_mask

    assert build_ignore_mask([]) is None


def test_update_accepts_and_persists_ignore_zones(tmp_path, monkeypatch):
    from catcam.config import store
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()
    zones = [{"x": 0, "y": 0.25, "w": 0.5, "h": 0.5}]

    assert settings.update({"motion_ignore_zones": zones}) == {}
    assert settings.motion_ignore_zones == [{"x": 0.0, "y": 0.25, "w": 0.5, "h": 0.5}]
    assert store.load()["settings"]["motion_ignore_zones"] == settings.motion_ignore_zones


@pytest.mark.parametrize(
    "zones",
    [
        "not a list",
        [{"x": 0, "y": 0, "w": 0.5}],
        [{"x": 0, "y": 0, "w": 0.5, "h": "big"}],
        [{"x": -0.1, "y": 0, "w": 0.5, "h": 0.5}],
        [{"x": 0.6, "y": 0, "w": 0.5, "h": 0.5}],
        [{"x": 0, "y": 0, "w": 0, "h": 0.5}],
        [{"x": 0, "y": 0, "w": 0.1, "h": 0.1}] * 21,
    ],
)
def test_update_rejects_invalid_ignore_zones(tmp_path, monkeypatch, zones):
    from catcam.config.settings import Settings

    isolated_config(monkeypatch, tmp_path)
    settings = Settings()

    errors = settings.update({"motion_ignore_zones": zones})

    assert "motion_ignore_zones" in errors
    assert settings.motion_ignore_zones == []


def test_invalid_zones_in_config_file_fall_back_to_none(tmp_path, monkeypatch):
    from catcam.config import settings as settings_module
    from catcam.config import store

    isolated_config(monkeypatch, tmp_path)
    document = store.load()
    document["settings"] = {"motion_threshold": 30.0, "motion_ignore_zones": [{"x": 2}]}
    store.save(document)

    loaded = settings_module._load_settings()

    assert loaded.motion_ignore_zones == []
    assert loaded.motion_threshold == 30.0
