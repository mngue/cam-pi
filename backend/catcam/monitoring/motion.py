import cv2
import numpy as np


class MotionDetector:
    def __init__(self, threshold: float = 25.0, min_area_percent: float = 0.5):
        """
        Args:
            threshold: Pixel difference threshold (0-255)
            min_area_percent: Minimum changed area as percent of frame
        """
        self.threshold = threshold
        self.min_area_percent = min_area_percent

    def _prepare(self, frame: bytes) -> np.ndarray:
        """Decode JPEG frame to a downscaled, blurred grayscale image."""
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_GRAYSCALE)
        small = cv2.resize(img, (320, 240))
        return cv2.GaussianBlur(small, (21, 21), 0)

    def detect(
        self,
        frame_a: bytes,
        frame_b: bytes,
        threshold: float | None = None,
        min_area_percent: float | None = None,
    ) -> bool:
        """Check if motion occurred between two frames.

        Args:
            frame_a: First JPEG image bytes
            frame_b: Second JPEG image bytes
            threshold: Pixel difference threshold override (0-255)
            min_area_percent: Minimum changed area override as percent of frame

        Returns:
            True if motion detected
        """
        thresh_val = threshold if threshold is not None else self.threshold
        area_val = min_area_percent if min_area_percent is not None else self.min_area_percent

        gray_a = self._prepare(frame_a)
        gray_b = self._prepare(frame_b)

        delta = cv2.absdiff(gray_a, gray_b)
        thresh = cv2.threshold(
            delta, thresh_val, 255, cv2.THRESH_BINARY
        )[1]

        changed_pixels = np.count_nonzero(thresh)
        total_pixels = thresh.shape[0] * thresh.shape[1]
        changed_percent = (changed_pixels / total_pixels) * 100

        return changed_percent >= area_val
