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
        self._prev_gray: np.ndarray | None = None

    def detect(self, frame: bytes) -> bool:
        """Check if motion is detected in frame.

        Args:
            frame: JPEG image bytes

        Returns:
            True if motion detected
        """
        # Decode JPEG to numpy array
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        # Convert to grayscale and blur
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (21, 21), 0)

        # First frame - no comparison possible
        if self._prev_gray is None:
            self._prev_gray = gray
            return False

        # Compute difference
        delta = cv2.absdiff(self._prev_gray, gray)
        thresh = cv2.threshold(delta, self.threshold, 255, cv2.THRESH_BINARY)[1]

        # Calculate changed area percentage
        changed_pixels = np.count_nonzero(thresh)
        total_pixels = thresh.shape[0] * thresh.shape[1]
        changed_percent = (changed_pixels / total_pixels) * 100

        # Update previous frame
        self._prev_gray = gray

        return changed_percent >= self.min_area_percent

    def reset(self):
        """Reset detector state."""
        self._prev_gray = None
