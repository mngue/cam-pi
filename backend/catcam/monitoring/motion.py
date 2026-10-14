from collections.abc import Iterable, Mapping

import cv2
import numpy as np

#: Size every frame is downscaled to before differencing.
FRAME_SIZE = (320, 240)


def build_ignore_mask(zones: Iterable[Mapping[str, float]]) -> np.ndarray | None:
    """Rasterize ignore zones into a FRAME_SIZE mask of pixels to keep (255).

    Zones are rectangles in normalized 0-1 frame coordinates
    (``{"x", "y", "w", "h"}``), so they survive resolution changes.
    Returns None when there is nothing to ignore.
    """
    width, height = FRAME_SIZE
    mask = np.full((height, width), 255, np.uint8)
    any_zone = False
    for zone in zones:
        x0 = round(zone["x"] * width)
        y0 = round(zone["y"] * height)
        x1 = round((zone["x"] + zone["w"]) * width)
        y1 = round((zone["y"] + zone["h"]) * height)
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = 0
            any_zone = True
    return mask if any_zone else None


class MotionDetector:
    def __init__(self, threshold: float = 25.0, min_area_percent: float = 0.5):
        """
        Args:
            threshold: Pixel difference threshold (0-255)
            min_area_percent: Minimum changed area as percent of frame
        """
        self.threshold = threshold
        self.min_area_percent = min_area_percent
        self._mask_key: tuple | None = None
        self._mask: np.ndarray | None = None

    def _ignore_mask(self, zones: Iterable[Mapping[str, float]] | None) -> np.ndarray | None:
        """Mask for ``zones``, rebuilt only when the zones change."""
        key = tuple((z["x"], z["y"], z["w"], z["h"]) for z in zones or ())
        if key != self._mask_key:
            self._mask = build_ignore_mask(zones or ())
            self._mask_key = key
        return self._mask

    def _prepare(self, frame: bytes, mask: np.ndarray | None = None) -> np.ndarray:
        """Decode JPEG frame to a downscaled, blurred grayscale image.

        Ignored pixels are blacked out before the blur, not after: the 21px
        kernel would otherwise smear motion inside a zone across its edge.
        """
        nparr = np.frombuffer(frame, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_GRAYSCALE)
        small = cv2.resize(img, FRAME_SIZE)
        if mask is not None:
            small = cv2.bitwise_and(small, mask)
        return cv2.GaussianBlur(small, (21, 21), 0)

    def detect(
        self,
        frame_a: bytes,
        frame_b: bytes,
        threshold: float | None = None,
        min_area_percent: float | None = None,
        ignore_zones: Iterable[Mapping[str, float]] | None = None,
    ) -> bool:
        """Check if motion occurred between two frames.

        Args:
            frame_a: First JPEG image bytes
            frame_b: Second JPEG image bytes
            threshold: Pixel difference threshold override (0-255)
            min_area_percent: Minimum changed area override as percent of frame
            ignore_zones: Normalized rectangles whose changes never count as
                motion. The area threshold stays relative to the whole frame,
                so masking part of it does not change how big a subject has
                to be elsewhere.

        Returns:
            True if motion detected
        """
        thresh_val = threshold if threshold is not None else self.threshold
        area_val = min_area_percent if min_area_percent is not None else self.min_area_percent

        mask = self._ignore_mask(ignore_zones)
        gray_a = self._prepare(frame_a, mask)
        gray_b = self._prepare(frame_b, mask)

        delta = cv2.absdiff(gray_a, gray_b)
        thresh = cv2.threshold(
            delta, thresh_val, 255, cv2.THRESH_BINARY
        )[1]
        if mask is not None:
            thresh = cv2.bitwise_and(thresh, mask)

        changed_pixels = np.count_nonzero(thresh)
        total_pixels = thresh.shape[0] * thresh.shape[1]
        changed_percent = (changed_pixels / total_pixels) * 100

        return changed_percent >= area_val
