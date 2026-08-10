"""Pick the most representative frame of a recording to use as its thumbnail.

The motion trigger frame is often the worst frame of a clip: the subject is
still entering the frame, or the trigger was a shadow. Analysis already samples
frames from the finished MP4 and runs the detector on them, so ranking those
samples costs almost nothing.

Kept free of camera, video, and model dependencies so the rule is unit-testable.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import sqrt

import cv2
import numpy as np

from catcam.monitoring.detection import SUBJECT_CLASSES, Detection

#: Sentinel frame index for the existing (motion trigger) thumbnail, which is
#: not one of the sampled frames and has no position in the video.
TRIGGER_FRAME_INDEX = -1


@dataclass(frozen=True)
class Candidate:
    """One sampled frame, already JPEG-encoded, with its ranking inputs."""

    frame_index: int
    jpeg: bytes
    subject_score: float
    sharpness: float


def score_detections(detections: Iterable[Detection]) -> float:
    """Prominence of the strongest cat/person in a frame; 0.0 when there is none.

    Confidence is scaled by the square root of the normalized box area so a
    distant but confident subject is not crushed to nearly zero, while a large
    subject still outranks a small one at equal confidence.
    """
    scores = [
        detection.confidence * sqrt(max(detection.w, 0.0) * max(detection.h, 0.0))
        for detection in detections
        if detection.class_name in SUBJECT_CLASSES
    ]
    return max(scores, default=0.0)


def sharpness(bgr_frame) -> float:
    """Variance of the Laplacian — low for motion-blurred or featureless frames."""
    gray = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def trigger_candidate(jpeg: bytes) -> Candidate | None:
    """Turn the existing thumbnail into a ranking candidate, or None if unusable.

    Promotion replaces the motion trigger frame, so the trigger has to compete
    for its own slot: otherwise a clip where all ten samples miss the subject
    can end up with a worse thumbnail than it started with. It is scored on
    sharpness only — subject score 0.0 — because it has no detections and
    re-running the detector on it is not worth the cost. That means it loses to
    any sampled frame with a cat or person, which is the desired outcome, and
    beats every subject-less sample that is blurrier than it.
    """
    if not jpeg:
        return None
    bgr = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    return Candidate(
        frame_index=TRIGGER_FRAME_INDEX,
        jpeg=jpeg,
        subject_score=0.0,
        sharpness=sharpness(bgr),
    )


def pick_best(candidates: Iterable[Candidate]) -> Candidate | None:
    """Best frame: strongest subject, ties broken by sharpness.

    Frames without a subject score 0.0, so when no frame has a cat or person the
    comparison falls through to sharpness alone. Returns None for no candidates,
    which callers treat as "leave the existing thumbnail alone".
    """
    return max(
        candidates,
        key=lambda candidate: (candidate.subject_score, candidate.sharpness),
        default=None,
    )
