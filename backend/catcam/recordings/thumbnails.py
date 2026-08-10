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

from catcam.monitoring.detection import SUBJECT_CLASSES, Detection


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
