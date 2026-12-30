"""HDMI capture card input through OpenCV (optional extra: ``pip install tvpilot[capture]``).

Which OpenCV backend works best depends on the card and the system. On Windows, Media
Foundation is tried first: with common USB HDMI sticks (such as MS2109 ones) DirectShow offers
only uncompressed YUY2, about 5 frames a second at 1080p against 27 with Media Foundation. A
backend that opens but delivers nothing, or only all-zero frames (what DirectShow shows when
the HDMI input has no signal), is passed over for the next one; if none shows a picture, the
first that delivered frames is kept, since the screen may really be black. On Linux the device
is read directly first (:mod:`tvpilot.video.v4l2`), which skips frames damaged on the USB link.
A camera that streams but stays silent is opened again a few times, and not handed to OpenCV,
whose reader would show the damaged frames: some cameras need a second start now and then.
"""

import sys
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from PIL import Image

from tvpilot.video.frames import FrameError
from tvpilot.video.opencv import import_cv2
from tvpilot.video.v4l2 import V4L2Capture

PROBE_SECONDS = 3.0  # how long a backend may take to deliver a picture, after opening
FRESH_SECONDS = 0.25  # reads closer together than this need no buffered frame dropped
REOPEN_AFTER = 2.0  # seconds of failed reads before the device is opened again
REOPEN_INTERVAL = 5.0  # at most one reopen attempt this often while it keeps failing
DIRECT = -1  # in place of an OpenCV backend number: read by V4L2Capture
DIRECT_TRIES = 6  # times a silent device is started before giving up: seen silent for 15 s
DIRECT_PAUSE = 1.0  # seconds between them; waiting on without a new start does not wake it
MAX_CAMERAS = 8  # indexes tried when listing cameras; computers rarely have more


@dataclass(frozen=True)
class Camera:
    """A capture device that opens, with the picture it showed (black without an HDMI signal)."""

    index: int
    backend: str
    preview: Image.Image


def backends(cv2: Any) -> list[tuple[str, int]]:
    """Capture backends to try, best first, for this platform."""
    if sys.platform == "win32":
        return [("MSMF", cv2.CAP_MSMF), ("DSHOW", cv2.CAP_DSHOW)]
    if sys.platform.startswith("linux"):
        return [("V4L2", DIRECT), ("default", cv2.CAP_ANY)]
    return [("default", cv2.CAP_ANY)]


class CaptureCardSource:
    """Reads frames from a video capture device (e.g. a USB HDMI capture card)."""

    def __init__(
        self,
        index: int = 0,
        *,
        width: int = 1280,
        height: int = 720,
        probe_seconds: float = PROBE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        prepare: Callable[[int], None] | None = None,
    ) -> None:
        """``prepare`` is called with the index each time the device has been opened, also after
        it dropped off and came back (which resets a camera's own settings)."""
        try:
            cv2 = import_cv2("capture cards")
        except ImportError as e:
            raise FrameError(str(e)) from e
        self._cv2: Any = cv2
        self._clock = clock
        self._prepare = prepare
        self._last_read = -float("inf")
        self._index, self._size, self._probe_seconds = index, (width, height), probe_seconds
        self._failing_since: float | None = None  # first failed read since the last good one
        self._last_reopen = -float("inf")
        self.backend = ""
        self.backend, self._capture = self._open_prepared()

    def _open_prepared(self) -> tuple[str, Any]:
        opened = self._open()
        if self._prepare is not None:
            self._prepare(self._index)
        return opened

    def _open(self) -> tuple[str, Any]:
        """Open the device with the first backend that shows a picture (see the module doc)."""
        cv2 = self._cv2
        fallback: tuple[str, Any] | None = None  # opened, but only black so far
        tried = []
        for name, api in backends(cv2):
            capture, picture = self._try(api)
            opened = capture.isOpened()
            if picture is True:
                if fallback is not None:
                    fallback[1].release()
                return name, capture
            if picture is False and fallback is None:
                fallback = (name, capture)  # maybe the screen really is black
                tried.append(f"{name}: black")
            else:
                reason = "no frames" if picture is None else "black"
                tried.append(f"{name}: {reason if opened else 'cannot open'}")
                capture.release()
            if api == DIRECT and opened and capture.readable:
                break  # it can be read directly: OpenCV would only add the damaged frames
        if fallback is None:
            raise FrameError(f"cannot open capture device {self._index} ({'; '.join(tried)})")
        return fallback

    def _try(self, api: int) -> tuple[Any, bool | None]:
        """Open the device with one backend; the capture, and what :func:`_probe` says of it."""
        cv2 = self._cv2
        if api != DIRECT:
            return self._probed(cv2.VideoCapture(self._index, api))
        for number in range(DIRECT_TRIES):
            if number:
                time.sleep(DIRECT_PAUSE)
            capture, picture = self._probed(V4L2Capture(self._index, cv2))
            if picture is not None or not capture.isOpened() or not capture.readable:
                break
            if number < DIRECT_TRIES - 1:
                capture.release()  # silent, or refused to start: try again
        return capture, picture

    def _probed(self, capture: Any) -> tuple[Any, bool | None]:
        if not capture.isOpened():
            return capture, None
        capture.set(self._cv2.CAP_PROP_FRAME_WIDTH, self._size[0])
        capture.set(self._cv2.CAP_PROP_FRAME_HEIGHT, self._size[1])
        return capture, _probe(capture, self._probe_seconds, self._clock)

    def capture(self) -> Image.Image:
        # After a pause the driver may hold a frame from before it: drop that one so we return
        # what is on screen now. A steady reader (the live view) always gets fresh frames, and
        # dropping one each time would halve its frame rate.
        if self._clock() - self._last_read > FRESH_SECONDS:
            self._capture.grab()
        ok, frame = self._capture.read()
        now = self._last_read = self._clock()
        if not ok or frame is None:
            self._failing_since = self._failing_since if self._failing_since is not None else now
            if now - self._failing_since >= REOPEN_AFTER:
                self._reopen(now)
            raise FrameError("capture device returned no frame")
        self._failing_since = None
        return Image.fromarray(self._cv2.cvtColor(frame, self._cv2.COLOR_BGR2RGB))

    def _reopen(self, now: float) -> None:
        """Open the device again: a USB device that dropped off and came back (Windows: MSMF
        "device invalidated") never delivers through the old handle again."""
        if now - self._last_reopen < REOPEN_INTERVAL:
            return
        self._last_reopen = now
        self._capture.release()
        try:
            self.backend, self._capture = self._open_prepared()
        except FrameError as e:
            self._capture = _Closed()
            raise FrameError(f"capture device lost, reopening failed: {e}") from e
        self._failing_since = None

    def close(self) -> None:
        self._capture.release()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def list_cameras(
    count: int = MAX_CAMERAS,
    *,
    skip: Collection[int] = (),
    open_source: Callable[[int], CaptureCardSource] = CaptureCardSource,
) -> list[Camera]:
    """The capture devices among the first ``count`` indexes that open, each with a frame.

    OpenCV cannot tell what a device is called, so the frame is how a person tells a capture
    card from a laptop's camera. ``skip`` leaves out indexes already in use: opening a device
    twice fails, or takes it away from its reader.
    """
    try:
        import_cv2("capture cards")
    except ImportError as e:
        raise FrameError(str(e)) from e
    found = []
    for index in range(count):
        if index in skip:
            continue
        try:
            with open_source(index) as source:
                found.append(Camera(index, source.backend, source.capture()))
        except FrameError:
            continue
    return found


class _Closed:
    """Stands in for a device that could not be opened again, until the next attempt."""

    def grab(self) -> bool:
        return False

    def read(self) -> tuple[bool, None]:
        return False, None

    def release(self) -> None:
        pass


def _probe(capture: Any, seconds: float, clock: Callable[[], float]) -> bool | None:
    """True once a frame with any picture arrives, False if frames came but all were zero,
    None if no frame came at all."""
    got_frames = False
    deadline = clock() + seconds
    while True:
        ok, frame = capture.read()
        if ok and frame is not None:
            got_frames = True
            if frame.max() > 0:
                return True
        else:
            time.sleep(0.01)  # a device that is still starting can fail reads very quickly
        if clock() >= deadline:
            return False if got_frames else None
