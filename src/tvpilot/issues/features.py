"""How alike two screens look, with OpenCV (optional extra: ``pip install 'tvpilot[capture]'``).

A screen is reduced to a :class:`Signature`: a small grayscale thumbnail for layout and a
hue/saturation histogram for color. Two signatures are compared with normalized correlation,
which ignores overall brightness and contrast, so a known bad screen still matches when the
capture card renders it a little darker or brighter. Scores run from 0 (unrelated) to 1 (same).
"""

import math
from dataclasses import dataclass
from typing import Any

from PIL import Image

THUMBNAIL = (64, 36)  # 16:9, small enough to ignore noise and compression artifacts
FLAT = 4.0  # gray-level standard deviation below which a screen is one flat color
STRUCTURE_WEIGHT = 0.7  # the rest is color


class FeatureError(Exception):
    """OpenCV is missing or an image could not be read."""


def _cv2() -> Any:
    try:
        import cv2  # noqa: PLC0415 - optional dependency
    except ImportError as e:
        raise FeatureError("issue detection needs OpenCV: pip install 'tvpilot[capture]'") from e
    return cv2


@dataclass(frozen=True)
class Signature:
    gray: Any  # float32 THUMBNAIL array
    hist: Any  # normalized hue/saturation histogram
    mean: float
    std: float


def signature(image: Image.Image) -> Signature:
    import numpy as np  # noqa: PLC0415 - comes with OpenCV

    cv2 = _cv2()
    rgb = np.asarray(image.convert("RGB"))
    small = cv2.resize(rgb, THUMBNAIL, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [18, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return Signature(gray, hist, float(gray.mean()), float(gray.std()))


def similarity(a: Signature, b: Signature) -> float:
    """0 (unrelated) to 1 (the same screen)."""
    cv2 = _cv2()
    if a.std < FLAT and b.std < FLAT:  # two flat screens (e.g. black): compare brightness
        structure = 1.0 - abs(a.mean - b.mean) / 255.0
    elif a.std < FLAT or b.std < FLAT:  # a flat screen is nothing like a busy one
        structure = 0.0
    else:
        structure = float(cv2.matchTemplate(a.gray, b.gray, cv2.TM_CCOEFF_NORMED)[0][0])
    color = float(cv2.compareHist(a.hist, b.hist, cv2.HISTCMP_CORREL))
    if math.isnan(color):  # a histogram with no variation has no correlation
        color = 0.0
    score = STRUCTURE_WEIGHT * max(structure, 0.0) + (1 - STRUCTURE_WEIGHT) * max(color, 0.0)
    return min(1.0, score)
