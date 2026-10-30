"""Loading OpenCV (the optional ``capture`` extra) the same way everywhere."""

import os
import sys
from typing import Any

INSTALL_HINT = "pip install 'tvpilot[capture]'"


def import_cv2(purpose: str) -> Any:
    """Import OpenCV, or raise ImportError naming what needed it and how to install it.

    On Windows, Media Foundation's hardware transforms make opening a USB capture card take
    tens of seconds (27 s against 1 s with an MS2109 stick), so they are turned off unless
    the user set the variable. OpenCV reads it when it loads, hence before the import.
    """
    if sys.platform == "win32":
        os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
    try:
        import cv2  # noqa: PLC0415 - optional dependency
    except ImportError as e:
        raise ImportError(f"{purpose} needs OpenCV: {INSTALL_HINT}") from e
    return cv2
