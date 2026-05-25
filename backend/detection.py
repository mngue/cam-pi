from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# MobileNet-SSD VOC class labels — index matches model output class IDs
_CLASSES = [
    "background", "aeroplane", "bicycle", "bird", "boat",
    "bottle", "bus", "car", "cat", "chair", "cow",
    "diningtable", "dog", "horse", "motorbike", "person",
    "pottedplant", "sheep", "sofa", "train", "tvmonitor",
]

SUBJECT_CLASSES = {"person", "cat"}

MODELS_DIR = Path(__file__).parent / "models"


@dataclass
class Detection:
    class_name: str
    confidence: float
    # Bounding box as fractions of the image's width/height (0.0–1.0)
    x: float
    y: float
    w: float
    h: float


class SubjectDetector:
    def __init__(self, confidence_threshold: float = 0.5):
        prototxt = MODELS_DIR / "MobileNetSSD_deploy.prototxt"
        caffemodel = MODELS_DIR / "MobileNetSSD_deploy.caffemodel"
        if not prototxt.exists() or not caffemodel.exists():
            raise FileNotFoundError(
                f"MobileNet-SSD model files not found in {MODELS_DIR}. "
                "Run scripts/download_models.sh to download them."
            )
        self.net = cv2.dnn.readNetFromCaffe(str(prototxt), str(caffemodel))
        self.confidence_threshold = confidence_threshold
        logger.info("SubjectDetector loaded (threshold=%.2f)", confidence_threshold)

    def detect(self, frame: bytes) -> list[Detection]:
        """Detect persons and cats in a JPEG frame. Returns empty list if none found."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return []

        blob = cv2.dnn.blobFromImage(img, 0.007843, (300, 300), 127.5)
        self.net.setInput(blob)
        raw = self.net.forward()  # shape (1, 1, N, 7)

        results: list[Detection] = []
        for det in raw[0, 0]:
            confidence = float(det[2])
            if confidence < self.confidence_threshold:
                continue
            class_idx = int(det[1])
            if class_idx >= len(_CLASSES):
                continue
            class_name = _CLASSES[class_idx]
            if class_name not in SUBJECT_CLASSES:
                continue

            x1 = max(0.0, float(det[3]))
            y1 = max(0.0, float(det[4]))
            x2 = min(1.0, float(det[5]))
            y2 = min(1.0, float(det[6]))
            results.append(Detection(
                class_name=class_name,
                confidence=confidence,
                x=x1,
                y=y1,
                w=x2 - x1,
                h=y2 - y1,
            ))
        return results

    def annotate(self, frame: bytes, detections: list[Detection]) -> bytes:
        """Draw bounding boxes with labels on a JPEG frame. Returns annotated JPEG bytes."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return frame

        ih, iw = img.shape[:2]
        for det in detections:
            x1 = int(det.x * iw)
            y1 = int(det.y * ih)
            x2 = int((det.x + det.w) * iw)
            y2 = int((det.y + det.h) * ih)
            label = f"{det.class_name} {det.confidence:.0%}"
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.putText(
                img, label, (x1, max(y1 - 6, 12)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1,
            )

        success, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return bytes(buf) if success else frame


_detector: SubjectDetector | None = None
_detector_lock = threading.Lock()


def get_detector() -> SubjectDetector:
    """Return the global SubjectDetector singleton. Creates it on first call.

    Thread-safe: uses double-checked locking so concurrent analysis threads
    don't race to load the model files.

    Raises FileNotFoundError if model files are not present.
    """
    global _detector
    if _detector is None:
        with _detector_lock:
            if _detector is None:
                from settings import get_settings
                _detector = SubjectDetector(
                    confidence_threshold=get_settings().detection_confidence
                )
    return _detector
