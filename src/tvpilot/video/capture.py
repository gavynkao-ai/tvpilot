"""HDMI capture card input through OpenCV (optional extra: ``pip install tvpilot[capture]``)."""

from types import TracebackType
from typing import Any, Self

from PIL import Image

from tvpilot.video.frames import FrameError


class CaptureCardSource:
    """Reads frames from a video capture device (e.g. a USB HDMI capture card)."""

    def __init__(self, index: int = 0, *, width: int = 1280, height: int = 720) -> None:
        try:
            import cv2  # noqa: PLC0415 - optional dependency
        except ImportError as e:
            raise FrameError("capture cards need OpenCV: pip install 'tvpilot[capture]'") from e
        self._cv2: Any = cv2
        self._capture: Any = cv2.VideoCapture(index)
        if not self._capture.isOpened():  # pragma: no cover - needs hardware
            raise FrameError(f"cannot open capture device {index}")
        self._capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)  # pragma: no cover
        self._capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)  # pragma: no cover

    def capture(self) -> Image.Image:  # pragma: no cover - needs hardware
        # Drop a buffered frame so we return what is on screen now, not a stale one.
        self._capture.grab()
        ok, frame = self._capture.read()
        if not ok:
            raise FrameError("capture device returned no frame")
        return Image.fromarray(self._cv2.cvtColor(frame, self._cv2.COLOR_BGR2RGB))

    def close(self) -> None:  # pragma: no cover - needs hardware
        self._capture.release()

    def __enter__(self) -> Self:  # pragma: no cover - needs hardware
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:  # pragma: no cover - needs hardware
        self.close()
