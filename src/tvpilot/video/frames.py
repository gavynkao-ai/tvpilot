"""Frame sources and helpers for comparing and encoding screenshots."""

import io
import sys
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx
from PIL import Image, ImageChops, ImageStat

from tvpilot.devices.simulator import SimulatedTV
from tvpilot.devices.simulator.render import render

SIGNATURE_SIZE = (160, 90)
PIXEL_CHANGE_LEVEL = 24  # a signature pixel "changed" if it moved by more than this (0-255)
# Fraction of changed signature pixels that counts as a screen change. Small enough to catch an
# icon swap (a play/pause toggle is ~0.002), large enough to ignore capture and JPEG noise.
CHANGE_THRESHOLD = 0.001
# Motion: a fraction of changed signature pixels between frames half a second apart. A paused
# picture through a capture card changes by 0; playing video by 0.15-0.7, but a film can hold a
# still shot for 2 s, and an on-screen clock or a fading overlay changes the picture once.
MOTION_THRESHOLD = 0.005
MOTION_INTERVAL = 0.5
# A Roku TV starts redrawing 0.2-0.3 s after a keypress, now and then only after 0.8 s.
REACT_TIMEOUT = 1.2
BLANK_THRESHOLD = 12.0  # mean brightness (0-255) below which a frame counts as blank


class FrameSource(Protocol):
    """Anything that can return the current TV picture."""

    def capture(self) -> Image.Image: ...


class FrameError(Exception):
    """A frame could not be captured."""


class SimulatorFrameSource:
    """Renders the in-process simulated TV."""

    def __init__(self, tv: SimulatedTV) -> None:
        self.tv = tv

    def capture(self) -> Image.Image:
        return render(self.tv.view())


class URLFrameSource:
    """Fetches a still image over HTTP, e.g. a standalone simulator's ``/sim/screenshot.png``."""

    def __init__(self, url: str, *, timeout: float = 5.0) -> None:
        self.url = url
        self._client = httpx.Client(timeout=timeout)

    def capture(self) -> Image.Image:
        try:
            response = self._client.get(self.url)
            response.raise_for_status()
            image = Image.open(io.BytesIO(response.content))
            image.load()
        except (httpx.HTTPError, OSError) as e:
            raise FrameError(f"cannot fetch frame from {self.url}: {e}") from e
        return image.convert("RGB")

    def close(self) -> None:
        self._client.close()


def signature(image: Image.Image) -> Image.Image:
    """A tiny grayscale thumbnail used to tell whether the screen changed."""
    return image.convert("L").resize(SIGNATURE_SIZE, Image.Resampling.BILINEAR)


def difference(a: Image.Image, b: Image.Image) -> float:
    """Fraction (0-1) of signature pixels that changed noticeably between two signatures."""
    changed = ImageChops.difference(a, b).point(lambda v: 255 if v > PIXEL_CHANGE_LEVEL else 0)
    return changed.histogram()[255] / (a.width * a.height)


def is_blank(image: Image.Image) -> bool:
    return _is_blank_signature(signature(image))


def _is_blank_signature(thumbnail: Image.Image) -> bool:
    return float(ImageStat.Stat(thumbnail).mean[0]) < BLANK_THRESHOLD


def encode_jpeg(
    image: Image.Image, *, max_width: int = 1024, quality: int = 75, fast: bool = False
) -> bytes:
    """Downscale (keeping aspect ratio) and JPEG-encode a frame for a model or a report.

    ``fast`` trades a little sharpness and size for speed, for the live view. It uses OpenCV
    when a capture card has already loaded it: about three times faster than Pillow, and it
    lets the capture thread run meanwhile.
    """
    if fast and image.mode == "RGB" and (cv2 := _loaded_cv2()) is not None:
        return _encode_with_opencv(cv2, image, max_width, quality)
    if image.width > max_width:
        height = round(image.height * max_width / image.width)
        resample = Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS
        image = image.resize((max_width, height), resample)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=not fast)
    return buffer.getvalue()


def _loaded_cv2() -> Any:
    """OpenCV if it is fully loaded, else None.

    Another thread (a camera scan) may be importing it right now: the module is then already in
    ``sys.modules`` but has none of its functions yet.
    """
    module = sys.modules.get("cv2")
    if module is None or getattr(getattr(module, "__spec__", None), "_initializing", False):
        return None
    return module


def _encode_with_opencv(cv2: Any, image: Image.Image, max_width: int, quality: int) -> bytes:
    import numpy as np  # noqa: PLC0415 - comes with OpenCV

    frame = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    if image.width > max_width:
        height = round(image.height * max_width / image.width)
        frame = cv2.resize(frame, (max_width, height), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:  # pragma: no cover - OpenCV encodes any 8-bit image
        raise FrameError("cannot encode the frame")
    return bytes(data)


def wait_for_stable(
    source: FrameSource,
    *,
    timeout: float = 5.0,
    interval: float = 0.3,
    quiet: float = 0.0,
    changed_from: Image.Image | None = None,
    react_timeout: float = REACT_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Image.Image:
    """Capture until the screen stops changing (animations finished), or until ``timeout``.

    The screen counts as settled once two consecutive frames match and nothing has changed for
    ``quiet`` seconds: a real TV draws a page in bursts with pauses of up to about 0.6 s. A
    black screen is still loading, so it does not count as settled before ``timeout``.

    ``changed_from`` is the signature of the screen before a key press. A real TV can take most
    of a second to react, and two matching frames of the old screen would look settled, so
    until the screen differs from it (or ``react_timeout`` passes) matching frames do not count.
    """
    started = clock()
    deadline = started + timeout
    react_deadline = started + min(react_timeout, timeout)
    previous = signature(source.capture())
    still_since = started
    while True:
        sleep(interval)
        frame = source.capture()
        current = signature(frame)
        now = clock()
        if now >= deadline:
            return frame
        if changed_from is not None:
            if difference(changed_from, current) < CHANGE_THRESHOLD and now < react_deadline:
                previous = current
                continue
            changed_from = None
        if difference(previous, current) >= CHANGE_THRESHOLD:
            still_since = now
        elif now - still_since >= quiet and not _is_blank_signature(current):
            return frame
        previous = current


def watch_motion(
    source: FrameSource,
    *,
    seconds: float,
    interval: float = MOTION_INTERVAL,
    sleep: Callable[[float], None] = time.sleep,
) -> list[float]:
    """How much the screen changed between frames ``interval`` apart, over ``seconds``."""
    previous = signature(source.capture())
    changes = []
    for _ in range(max(2, round(seconds / interval))):
        sleep(interval)
        current = signature(source.capture())
        changes.append(difference(previous, current))
        previous = current
    return changes
