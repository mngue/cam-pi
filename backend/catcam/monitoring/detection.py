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
# 320 input fits the Edge TPU's on-chip SRAM; at 640 the weights spill to the
# host and most of the speedup is lost.
EDGETPU_MODEL_PATH = MODELS_DIR / "yolo11n_full_integer_quant_edgetpu.tflite"
EDGETPU_DELEGATE = "libedgetpu.so.1"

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


class _OnnxBackend:
    """YOLO11n through ONNX Runtime on the CPU: 640 float NCHW input."""

    name = "cpu"
    input_size = 640

    def __init__(self):
        if not MODEL_PATH.exists():
            raise FileNotFoundError(
                f"YOLO model not found at {MODEL_PATH}. "
                "Run scripts/download_models.sh to download it."
            )
        
        self.session = ort.InferenceSession(
            str(MODEL_PATH), providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name

    def run(self, rgb: np.ndarray) -> np.ndarray:
        blob = (rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]  # NCHW
        # (1, 84, 8400), boxes already in input pixels
        return self.session.run(None, {self.input_name: blob})[0][0]


class _EdgeTpuBackend:
    """YOLO11n full-integer TFLite on a Coral Edge TPU: 320 quantized NHWC input."""

    name = "edgetpu"

    def __init__(self):
        if not EDGETPU_MODEL_PATH.exists():
            raise FileNotFoundError(f"Edge TPU model not found at {EDGETPU_MODEL_PATH}")
        from ai_edge_litert.interpreter import Interpreter, load_delegate

        self.interpreter = Interpreter(
            model_path=str(EDGETPU_MODEL_PATH),
            experimental_delegates=[load_delegate(EDGETPU_DELEGATE)],
        )
        self.interpreter.allocate_tensors()
        self._input = self.interpreter.get_input_details()[0]
        self._output = self.interpreter.get_output_details()[0]
        self.input_size = int(self._input["shape"][1])

    def run(self, rgb: np.ndarray) -> np.ndarray:
        blob = _quantize(rgb.astype(np.float32) / 255.0, self._input)[None, ...]  # NHWC
        self.interpreter.set_tensor(self._input["index"], blob)
        self.interpreter.invoke()
        raw = _dequantize(self.interpreter.get_tensor(self._output["index"]), self._output)[0]
        # (84, 2100) with normalized boxes; scale them to input pixels like ONNX.
        raw[:4] *= self.input_size
        return raw


def _quantize(values: np.ndarray, details: dict) -> np.ndarray:
    dtype = details["dtype"]
    if not np.issubdtype(dtype, np.integer):
        return values.astype(dtype)
    scale, zero_point = details["quantization"]
    info = np.iinfo(dtype)
    return np.clip(np.round(values / scale + zero_point), info.min, info.max).astype(dtype)


def _dequantize(values: np.ndarray, details: dict) -> np.ndarray:
    if not np.issubdtype(values.dtype, np.integer):
        return values.astype(np.float32)
    scale, zero_point = details["quantization"]
    return (values.astype(np.float32) - zero_point) * scale


# Only ever keep COCO class IDs that map to a SUBJECT_CLASSES name.
_KEEP_IDS = {i: name for i, name in enumerate(_COCO_CLASSES) if name in SUBJECT_CLASSES}


def _postprocess(
    raw: np.ndarray, input_size: int, confidence_threshold: float
) -> list[Detection]:
    """Turn a (84, N) YOLO head with boxes in input pixels into subject Detections."""
    preds = raw.T  # (N, 84)
    boxes = preds[:, :4]   # cx, cy, w, h in input-size pixels
    scores = preds[:, 4:]  # (N, 80)

    # Restrict to subject classes early
    keep_ids = list(_KEEP_IDS.keys())
    subj_scores = scores[:, keep_ids]            # (N, K)
    best_subj_idx = np.argmax(subj_scores, 1)    # (N,) -> 0..K-1
    best_subj_conf = subj_scores[np.arange(len(subj_scores)), best_subj_idx]

    mask = best_subj_conf >= confidence_threshold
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
        confidence_threshold,
        _NMS_IOU,
    )
    if len(keep) == 0:
        return []
    # OpenCV returns either a list of indices or a (N,1) ndarray depending on build.
    keep_idx = np.array(keep).flatten()

    results: list[Detection] = []
    for i in keep_idx:
        class_name = _KEEP_IDS[keep_ids[int(cls_idx_local[i])]]
        x1 = max(0.0, float(nms_boxes[i, 0]) / input_size)
        y1 = max(0.0, float(nms_boxes[i, 1]) / input_size)
        bw = min(1.0 - x1, float(nms_boxes[i, 2]) / input_size)
        bh = min(1.0 - y1, float(nms_boxes[i, 3]) / input_size)
        results.append(Detection(
            class_name=class_name,
            confidence=float(confs_f[i]),
            x=x1, y=y1, w=bw, h=bh,
        ))
    return results


class SubjectDetector:
    def __init__(self, confidence_threshold: float = 0.5, backend=None):
        self._backend = backend if backend is not None else _OnnxBackend()
        self.backend: str = self._backend.name
        self.confidence_threshold = confidence_threshold
        logger.info(
            "SubjectDetector loaded (yolo11n on %s, input=%d, threshold=%.2f, classes=%s)",
            self.backend, self._backend.input_size, confidence_threshold,
            sorted(SUBJECT_CLASSES),
        )

    def detect(self, frame: bytes) -> list[Detection]:
        """Detect persons and cats in a JPEG frame. Returns empty list if none found."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            return []

        # Squash to the square model input (we accept aspect-ratio distortion —
        # fractions still map back correctly to the original image, which is all
        # we store).
        size = self._backend.input_size
        rgb = cv2.cvtColor(cv2.resize(img, (size, size)), cv2.COLOR_BGR2RGB)
        return _postprocess(self._backend.run(rgb), size, self.confidence_threshold)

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


def _load_backend():
    """Prefer a Coral Edge TPU when one is usable, else fall back to the CPU."""
    try:
        return _EdgeTpuBackend()
    except Exception as exc:
        logger.info("Edge TPU unavailable (%s); using CPU inference", exc)
    return _OnnxBackend()


def get_detector() -> SubjectDetector:
    """Return the global SubjectDetector singleton. Creates it on first call.

    Thread-safe: uses double-checked locking so concurrent analysis threads
    don't race to load the model file.

    Raises FileNotFoundError if no model file is present.
    """
    global _detector
    if _detector is None:
        with _detector_lock:
            if _detector is None:
                from catcam.config.settings import get_settings

                _detector = SubjectDetector(
                    confidence_threshold=get_settings().detection_confidence,
                    backend=_load_backend(),
                )
    return _detector


def current_backend() -> str | None:
    """Name of the loaded inference backend ("edgetpu" or "cpu"), or None if not loaded."""
    detector = _detector
    return detector.backend if detector is not None else None


def warm_detector() -> None:
    """Load the detector in the background so Coral detection happens (and is
    logged) at startup rather than after the first recording."""

    def load():
        try:
            get_detector()
        except FileNotFoundError as exc:
            logger.warning("Detector not loaded: %s", exc)
        except Exception:
            logger.exception("Detector failed to load")

    threading.Thread(target=load, name="detector-warmup", daemon=True).start()
