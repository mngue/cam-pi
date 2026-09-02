import numpy as np
import pytest

from catcam.monitoring.detection import Detection
import cv2

from catcam.recordings.thumbnails import (
    SMALL_THUMBNAIL_NAME,
    SMALL_THUMBNAIL_WIDTH,
    TRIGGER_FRAME_INDEX,
    Candidate,
    pick_best,
    score_detections,
    sharpness,
    trigger_candidate,
    write_small_thumbnail,
)


def _det(class_name="cat", confidence=0.9, w=0.2, h=0.2):
    return Detection(class_name=class_name, confidence=confidence, x=0.1, y=0.1, w=w, h=h)


def _cand(index, subject=0.0, sharp=0.0):
    return Candidate(
        frame_index=index,
        jpeg=f"frame-{index}".encode(),
        subject_score=subject,
        sharpness=sharp,
    )


def test_score_is_zero_without_detections():
    assert score_detections([]) == 0.0


def test_bigger_box_scores_higher_at_equal_confidence():
    assert score_detections([_det(w=0.4, h=0.4)]) > score_detections([_det(w=0.1, h=0.1)])


def test_higher_confidence_scores_higher_at_equal_box_size():
    assert score_detections([_det(confidence=0.95)]) > score_detections([_det(confidence=0.55)])


def test_score_uses_the_strongest_subject_in_the_frame():
    dets = [_det(confidence=0.6, w=0.1, h=0.1), _det(confidence=0.95, w=0.5, h=0.5)]
    assert score_detections(dets) == pytest.approx(0.95 * 0.5)


def test_non_subject_classes_do_not_count_as_subjects():
    assert score_detections([_det(class_name="dog")]) == 0.0


def test_sharpness_is_higher_for_a_detailed_frame():
    rng = np.random.default_rng(0)
    detailed = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    flat = np.full((64, 64, 3), 128, dtype=np.uint8)
    assert sharpness(detailed) > sharpness(flat)


def test_subject_frame_beats_a_sharper_empty_frame():
    best = pick_best([_cand(0, subject=0.0, sharp=900.0), _cand(1, subject=0.05, sharp=10.0)])
    assert best.frame_index == 1


def test_highest_subject_score_wins():
    best = pick_best([_cand(0, subject=0.2, sharp=500.0), _cand(1, subject=0.6, sharp=10.0)])
    assert best.frame_index == 1


def test_equal_subject_scores_break_toward_the_sharper_frame():
    best = pick_best([_cand(0, subject=0.4, sharp=10.0), _cand(1, subject=0.4, sharp=99.0)])
    assert best.frame_index == 1


def test_all_empty_frames_fall_back_to_the_sharpest():
    best = pick_best([_cand(0, sharp=10.0), _cand(1, sharp=250.0), _cand(2, sharp=99.0)])
    assert best.frame_index == 1


def test_empty_input_returns_none():
    assert pick_best([]) is None


def test_trigger_candidate_scores_the_existing_jpeg():
    rng = np.random.default_rng(1)
    detailed = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    jpeg = bytes(cv2.imencode(".jpg", detailed)[1])

    candidate = trigger_candidate(jpeg)

    assert candidate is not None
    assert candidate.frame_index == TRIGGER_FRAME_INDEX
    assert candidate.jpeg == jpeg
    assert candidate.subject_score == 0.0
    assert candidate.sharpness > 0.0


def test_trigger_candidate_returns_none_for_undecodable_bytes():
    assert trigger_candidate(b"not-a-jpeg") is None
    assert trigger_candidate(b"") is None


def test_trigger_candidate_loses_to_any_subject_frame():
    rng = np.random.default_rng(2)
    jpeg = bytes(cv2.imencode(".jpg", rng.integers(0, 255, (64, 64, 3), dtype=np.uint8))[1])
    trigger = trigger_candidate(jpeg)

    best = pick_best([trigger, _cand(4, subject=0.01, sharp=1.0)])
    assert best.frame_index == 4


def test_trigger_candidate_wins_when_it_is_sharpest_and_nothing_has_a_subject():
    rng = np.random.default_rng(3)
    jpeg = bytes(cv2.imencode(".jpg", rng.integers(0, 255, (64, 64, 3), dtype=np.uint8))[1])
    trigger = trigger_candidate(jpeg)

    best = pick_best([_cand(0, sharp=1.0), trigger, _cand(1, sharp=5.0)])
    assert best.frame_index == TRIGGER_FRAME_INDEX


def _jpeg(width, height, seed=7):
    """A noisy JPEG of the given size — noise keeps it from compressing to nothing."""
    rng = np.random.default_rng(seed)
    frame = rng.integers(0, 255, (height, width, 3), dtype=np.uint8)
    return bytes(cv2.imencode(".jpg", frame)[1])


def _decode_size(path):
    bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert bgr is not None, f"{path} did not decode"
    return bgr.shape[1], bgr.shape[0]


def test_write_small_thumbnail_downscales_to_the_display_width(tmp_path):
    target = tmp_path / SMALL_THUMBNAIL_NAME

    assert write_small_thumbnail(_jpeg(1920, 1080), target) is True

    width, height = _decode_size(target)
    assert width == SMALL_THUMBNAIL_WIDTH
    # 1920x1080 is 16:9, so 320 wide lands on 180 high.
    assert height == 180


def test_write_small_thumbnail_is_much_smaller_than_the_full_frame(tmp_path):
    source = _jpeg(1920, 1080)
    target = tmp_path / SMALL_THUMBNAIL_NAME

    write_small_thumbnail(source, target)

    assert target.stat().st_size < len(source) / 4


def test_write_small_thumbnail_does_not_upscale_a_smaller_source(tmp_path):
    target = tmp_path / SMALL_THUMBNAIL_NAME

    write_small_thumbnail(_jpeg(160, 120), target)

    assert _decode_size(target) == (160, 120)


def test_write_small_thumbnail_reports_failure_on_undecodable_bytes(tmp_path):
    target = tmp_path / SMALL_THUMBNAIL_NAME

    assert write_small_thumbnail(b"not-a-jpeg", target) is False
    assert not target.exists()


def test_write_small_thumbnail_reports_failure_on_empty_bytes(tmp_path):
    target = tmp_path / SMALL_THUMBNAIL_NAME

    assert write_small_thumbnail(b"", target) is False
    assert not target.exists()


def test_write_small_thumbnail_leaves_no_temp_file_behind(tmp_path):
    """The write goes through a temp file so a concurrent read never sees a
    half-written JPEG; the temp file must not survive the rename."""
    write_small_thumbnail(_jpeg(1920, 1080), tmp_path / SMALL_THUMBNAIL_NAME)

    assert [p.name for p in tmp_path.iterdir()] == [SMALL_THUMBNAIL_NAME]


def test_write_small_thumbnail_replaces_an_existing_file(tmp_path):
    target = tmp_path / SMALL_THUMBNAIL_NAME
    target.write_bytes(b"stale")

    assert write_small_thumbnail(_jpeg(1920, 1080), target) is True

    assert _decode_size(target) == (SMALL_THUMBNAIL_WIDTH, 180)
