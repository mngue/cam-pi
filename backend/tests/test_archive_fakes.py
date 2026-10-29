import cv2

from tests.archive_fakes import FakeDetector, detection, synthetic_clip


def test_synthetic_clip_decodes_with_the_expected_frame_count(tmp_path):
    path = synthetic_clip(tmp_path / "video.mp4", frames=24, fps=12.0)

    cap = cv2.VideoCapture(str(path))
    try:
        assert cap.isOpened()
        assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 24
        assert round(cap.get(cv2.CAP_PROP_FPS)) == 12
        ok, frame = cap.read()
        assert ok and frame.shape == (240, 320, 3)
    finally:
        cap.release()


def test_fake_detector_returns_hits_by_call_index():
    det = FakeDetector({1: [detection("cat")]})
    assert det.detect(b"x") == []
    assert det.detect(b"x")[0].class_name == "cat"
    assert det.annotate(b"frame", []).endswith(b"<annotated>")
