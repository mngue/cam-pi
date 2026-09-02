"""Pick the most representative frame of a recording to use as its thumbnail.

The motion trigger frame is often the worst frame of a clip: the subject is
still entering the frame, or the trigger was a shadow. Analysis already samples
frames from the finished MP4 and runs the detector on them, so ranking those
samples costs almost nothing.

Kept free of camera, video, and model dependencies so the rule is unit-testable.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass
from math import sqrt
from pathlib import Path

import cv2
import numpy as np

from catcam.monitoring.detection import SUBJECT_CLASSES, Detection

logger = logging.getLogger(__name__)

#: Sentinel frame index for the existing (motion trigger) thumbnail, which is
#: not one of the sampled frames and has no position in the video.
TRIGGER_FRAME_INDEX = -1

#: Filename of the downscaled copy the recordings list is served.
SMALL_THUMBNAIL_NAME = "thumbnail_sm.jpg"

#: The list paints thumbnails into an 80px-wide box (see .recording-thumbnail in
#: styles/recordings.css). 320 leaves headroom for 2x and 3x displays without
#: shipping a 1920px frame to draw a postage stamp.
SMALL_THUMBNAIL_WIDTH = 320

#: Quality 80 is visually indistinguishable at this size and roughly halves the
#: bytes against OpenCV's default of 95.
SMALL_THUMBNAIL_QUALITY = 80


def write_small_thumbnail(jpeg: bytes, path: Path) -> bool:
    """Write a downscaled copy of ``jpeg`` to ``path``; True when one lands.

    ``thumbnail.jpg`` stays full resolution because promotion ranks it on
    Laplacian variance, which is scale-dependent — downscaling it in place would
    silently change how the trigger frame competes. This derivative exists only
    to be served, and never feeds ranking.

    Best-effort by contract: a source that will not decode returns False rather
    than raising, so a bad frame costs a recording its small thumbnail (the
    route falls back to the full-size one) and nothing else.
    """
    if not jpeg:
        return False
    bgr = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        return False

    height, width = bgr.shape[:2]
    if width > SMALL_THUMBNAIL_WIDTH:
        scale = SMALL_THUMBNAIL_WIDTH / width
        bgr = cv2.resize(
            bgr,
            (SMALL_THUMBNAIL_WIDTH, max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    success, buf = cv2.imencode(
        ".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), SMALL_THUMBNAIL_QUALITY]
    )
    if not success:
        return False

    # Write beside the target and rename over it: analysis rewrites this file
    # while GET /recordings/{id}/thumbnail may be reading it, and a truncating
    # write would hand that request a half-written JPEG. os.replace is atomic
    # within a directory, which is why the temp file lives in the same one.
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        tmp_path.write_bytes(bytes(buf))
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return True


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
