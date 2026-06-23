from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

logger = logging.getLogger(__name__)

# COCO class index → name (YOLO11n is trained on COCO)
_COCO_CLASSES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
    "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
    "skateboard", "surfboard", "tennis racket", "bottle", "wine glass", "cup",
    "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear", "hair drier",
    "toothbrush",
]

# We only keep these classes; everything else is discarded after the YOLO head.
SUBJECT_CLASSES = {"person", "cat"}

MODELS_DIR = Path(__file__).resolve().parents[2] / "models"
MODEL_PATH = MODELS_DIR / "yolo11n.onnx"

# YOLO11 input size and NMS IoU threshold.
_INPUT_SIZE = 640
_NMS_IOU = 0.45


@dataclass
class Detection:
    class_name: str
    confidence: float
    # Bounding box as fractions of the source image's width/height (0.0–1.0)
    x: float
    y: float
    w: float
    h: float


class SubjectDetector:
    def __init__(self, confidence_threshold: float = 0.5):
        if not MODEL_PATH.exists():
            raise FileNotFoundError(
                f"YOLO model not found at {MODEL_PATH}. "
                "Run scripts/download_models.sh to download it."
            )
        self.session = ort.InferenceSession(
            str(MODEL_PATH), providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name
        self.confidence_threshold = confidence_threshold
        # Only ever keep COCO class IDs that map to a SUBJECT_CLASSES name.
        self._keep_ids = {
            i: name for i, name in enumerate(_COCO_CLASSES) if name in SUBJECT_CLASSES
        }
        logger.info(
            "SubjectDetector loaded (yolo11n, threshold=%.2f, classes=%s)",
            confidence_threshold, sorted(SUBJECT_CLASSES),
        )

    def detect(self, frame: bytes) -> list[Detection]:
        """Detect persons and cats in a JPEG frame. Returns empty list if none found."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return []

        # Resize to 640x640 (we accept aspect-ratio squashing — fractions still
        # map back correctly to the original image, which is all we store).
        resized = cv2.resize(img, (_INPUT_SIZE, _INPUT_SIZE))
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = rgb.transpose(2, 0, 1)[None, ...]  # NCHW

        raw = self.session.run(None, {self.input_name: blob})[0]
        # raw shape: (1, 84, 8400) → drop batch, transpose to (8400, 84)
        preds = raw[0].T  # (8400, 84)
        boxes = preds[:, :4]   # cx, cy, w, h in 640-space
        scores = preds[:, 4:]  # (8400, 80)

        # Restrict to subject classes early
        keep_ids = list(self._keep_ids.keys())
        if not keep_ids:
            return []
        subj_scores = scores[:, keep_ids]            # (8400, K)
        best_subj_idx = np.argmax(subj_scores, 1)    # (8400,) -> 0..K-1
        best_subj_conf = subj_scores[np.arange(len(subj_scores)), best_subj_idx]

        mask = best_subj_conf >= self.confidence_threshold
        if not mask.any():
            return []

        boxes_f = boxes[mask]
        confs_f = best_subj_conf[mask].astype(np.float32)
        cls_idx_local = best_subj_idx[mask]

        # Convert (cx, cy, w, h) → (x1, y1, w, h) in pixels for NMSBoxes
        x = boxes_f[:, 0] - boxes_f[:, 2] / 2
        y = boxes_f[:, 1] - boxes_f[:, 3] / 2
        w = boxes_f[:, 2]
        h = boxes_f[:, 3]
        nms_boxes = np.stack([x, y, w, h], axis=1).astype(np.float32)

        keep = cv2.dnn.NMSBoxes(
            nms_boxes.tolist(),
            confs_f.tolist(),
            self.confidence_threshold,
            _NMS_IOU,
        )
        if len(keep) == 0:
            return []
        # OpenCV returns either a list of indices or a (N,1) ndarray depending on build.
        keep_idx = np.array(keep).flatten()

        results: list[Detection] = []
        for i in keep_idx:
            class_name = self._keep_ids[keep_ids[int(cls_idx_local[i])]]
            x1 = max(0.0, float(nms_boxes[i, 0]) / _INPUT_SIZE)
            y1 = max(0.0, float(nms_boxes[i, 1]) / _INPUT_SIZE)
            bw = min(1.0 - x1, float(nms_boxes[i, 2]) / _INPUT_SIZE)
            bh = min(1.0 - y1, float(nms_boxes[i, 3]) / _INPUT_SIZE)
            results.append(Detection(
                class_name=class_name,
                confidence=float(confs_f[i]),
                x=x1, y=y1, w=bw, h=bh,
            ))
        return results

    def annotate(self, frame: bytes, detections: list[Detection]) -> bytes:
        """Draw bounding boxes with labels on a JPEG frame. Returns annotated JPEG bytes."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return frame

        ih, iw = img.shape[:2]
        # OpenCV uses BGR, so red is (0, 0, 255).
        red = (0, 0, 255)
        for det in detections:
            x1 = int(det.x * iw)
            y1 = int(det.y * ih)
            x2 = int((det.x + det.w) * iw)
            y2 = int((det.y + det.h) * ih)
            label = f"{det.class_name} {det.confidence:.0%}"
            cv2.rectangle(img, (x1, y1), (x2, y2), red, 2)
            cv2.putText(
                img, label, (x1, max(y1 - 6, 12)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, red, 1,
            )

        success, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return bytes(buf) if success else frame


_detector: SubjectDetector | None = None
_detector_lock = threading.Lock()


def get_detector() -> SubjectDetector:
    """Return the global SubjectDetector singleton. Creates it on first call.

    Thread-safe: uses double-checked locking so concurrent analysis threads
    don't race to load the model file.

    Raises FileNotFoundError if the model file is not present.
    """
    global _detector
    if _detector is None:
        with _detector_lock:
            if _detector is None:
                from catcam.config.settings import get_settings

                _detector = SubjectDetector(
                    confidence_threshold=get_settings().detection_confidence
                )
    return _detector
