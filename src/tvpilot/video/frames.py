"""Frame sources and helpers for comparing and encoding screenshots."""

import io
import time
from collections.abc import Callable
from typing import Protocol

import httpx
from PIL import Image, ImageChops, ImageStat

from tvpilot.devices.simulator import SimulatedTV
from tvpilot.devices.simulator.render import render

SIGNATURE_SIZE = (160, 90)
PIXEL_CHANGE_LEVEL = 24  # a signature pixel "changed" if it moved by more than this (0-255)
# Fraction of changed signature pixels that counts as a screen change. Small enough to catch an
# icon swap (a play/pause toggle is ~0.002), large enough to ignore capture and JPEG noise.
CHANGE_THRESHOLD = 0.001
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
    return float(ImageStat.Stat(signature(image)).mean[0]) < BLANK_THRESHOLD


def encode_jpeg(image: Image.Image, *, max_width: int = 1024, quality: int = 75) -> bytes:
    """Downscale (keeping aspect ratio) and JPEG-encode a frame for a model or a report."""
    if image.width > max_width:
        height = round(image.height * max_width / image.width)
        image = image.resize((max_width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def wait_for_stable(
    source: FrameSource,
    *,
    timeout: float = 5.0,
    interval: float = 0.3,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Image.Image:
    """Capture until two consecutive frames match (animations finished), or until ``timeout``."""
    deadline = clock() + timeout
    previous = source.capture()
    while True:
        sleep(interval)
        current = source.capture()
        if difference(signature(previous), signature(current)) < CHANGE_THRESHOLD:
            return current
        if clock() >= deadline:
            return current
        previous = current
