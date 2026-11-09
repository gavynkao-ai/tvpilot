import io

import httpx
import pytest
from PIL import Image

from tvpilot.devices.simulator import SimulatedTV, SimulatorServer
from tvpilot.video import (
    FrameError,
    SimulatorFrameSource,
    URLFrameSource,
    encode_jpeg,
    is_blank,
    wait_for_stable,
)
from tvpilot.video.capture import CaptureCardSource
from tvpilot.video.frames import CHANGE_THRESHOLD, difference, signature


def solid(color: tuple[int, int, int], size: tuple[int, int] = (1280, 720)) -> Image.Image:
    return Image.new("RGB", size, color)


class ScriptedSource:
    def __init__(self, frames: list[Image.Image]) -> None:
        self.frames = frames
        self.captures = 0

    def capture(self) -> Image.Image:
        frame = self.frames[min(self.captures, len(self.frames) - 1)]
        self.captures += 1
        return frame


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def __call__(self) -> float:
        return self.now


def test_encode_jpeg_downscales_and_keeps_aspect() -> None:
    data = encode_jpeg(solid((10, 20, 30)), max_width=640)
    image = Image.open(io.BytesIO(data))
    assert image.format == "JPEG"
    assert image.size == (640, 360)


def test_encode_jpeg_never_upscales() -> None:
    image = Image.open(io.BytesIO(encode_jpeg(solid((0, 0, 0), (320, 180)), max_width=640)))
    assert image.size == (320, 180)


def test_difference_and_blank() -> None:
    dark, light = solid((0, 0, 0)), solid((200, 200, 200))
    assert difference(signature(dark), signature(dark)) == 0
    assert difference(signature(dark), signature(light)) == 1.0
    assert is_blank(dark)
    assert not is_blank(light)


def test_wait_for_stable_returns_once_frames_match() -> None:
    frames = [solid((0, 0, 0)), solid((90, 90, 90)), solid((200, 0, 0)), solid((200, 0, 0))]
    source, clock = ScriptedSource(frames), FakeClock()
    result = wait_for_stable(source, timeout=10, interval=0.5, sleep=clock.sleep, clock=clock)
    assert result.getpixel((0, 0)) == (200, 0, 0)
    assert source.captures == 4
    assert clock.now == 1.5


def test_wait_for_stable_gives_up_at_timeout() -> None:
    frames = [solid((255 * (n % 2),) * 3) for n in range(100)]  # flickers forever
    clock = FakeClock()
    wait_for_stable(ScriptedSource(frames), timeout=2, interval=0.5, sleep=clock.sleep, clock=clock)
    assert clock.now == 2


def test_small_changes_count_but_noise_does_not(tv: SimulatedTV) -> None:
    source = SimulatorFrameSource(tv)
    tv.launch("1001")
    paused = signature(source.capture())
    tv.press("Play")  # only the play/pause icon and its label change
    assert difference(paused, signature(source.capture())) > CHANGE_THRESHOLD
    noisy = source.capture().point(lambda v: min(255, v + 10))  # uniform brightness shift
    assert difference(signature(source.capture()), signature(noisy)) < CHANGE_THRESHOLD


def test_simulator_source_tracks_state(tv: SimulatedTV) -> None:
    source = SimulatorFrameSource(tv)
    before = signature(source.capture())
    tv.press("Down")
    assert difference(before, signature(source.capture())) > 0


def test_url_source_reads_simulator_screenshot(sim_server: SimulatorServer) -> None:
    source = URLFrameSource(f"http://{sim_server.host}:{sim_server.port}/sim/screenshot.png")
    try:
        assert source.capture().size == (1280, 720)
    finally:
        source.close()


def test_url_source_errors() -> None:
    source = URLFrameSource("http://127.0.0.1:9/none.png", timeout=0.5)
    with pytest.raises(FrameError, match="cannot fetch frame"):
        source.capture()


def test_url_source_rejects_non_images(monkeypatch: pytest.MonkeyPatch) -> None:
    source = URLFrameSource("http://tv.test/screen.png")
    monkeypatch.setattr(
        source._client,
        "get",
        lambda url: httpx.Response(200, content=b"not an image", request=httpx.Request("GET", url)),
    )
    with pytest.raises(FrameError):
        source.capture()


def test_capture_card_without_opencv(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins  # noqa: PLC0415

    real_import = builtins.__import__

    def no_cv2(name: str, *args: object, **kwargs: object) -> object:
        if name == "cv2":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", no_cv2)
    with pytest.raises(FrameError, match=r"tvpilot\[capture\]"):
        CaptureCardSource(0)


def test_fast_encoding_uses_opencv_when_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    import io  # noqa: PLC0415
    import sys  # noqa: PLC0415

    import cv2  # noqa: PLC0415, F401 - loaded, as with a capture card

    from tvpilot.video.frames import encode_jpeg  # noqa: PLC0415

    image = Image.new("RGB", (1280, 720), (200, 40, 40))
    with Image.open(io.BytesIO(encode_jpeg(image, max_width=960, fast=True))) as fast:
        assert fast.size == (960, 540)
        red = fast.getpixel((10, 10))
        assert isinstance(red, tuple)
        assert abs(red[0] - 200) < 8  # colors stay in RGB order
    monkeypatch.delitem(sys.modules, "cv2")  # without OpenCV: Pillow
    with Image.open(io.BytesIO(encode_jpeg(image, max_width=960, fast=True))) as slow:
        assert slow.size == (960, 540)


def test_fast_encoding_skips_opencv_while_another_thread_imports_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io  # noqa: PLC0415
    import sys  # noqa: PLC0415
    import types  # noqa: PLC0415
    from importlib.machinery import ModuleSpec  # noqa: PLC0415

    from tvpilot.video.frames import encode_jpeg  # noqa: PLC0415

    half_loaded = types.ModuleType("cv2")  # what a camera scan's import leaves meanwhile
    half_loaded.__spec__ = ModuleSpec("cv2", None)
    half_loaded.__spec__._initializing = True  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cv2", half_loaded)
    image = Image.new("RGB", (1280, 720), (200, 40, 40))
    with Image.open(io.BytesIO(encode_jpeg(image, max_width=960, fast=True))) as frame:
        assert frame.size == (960, 540)  # Pillow, instead of an AttributeError


def test_wait_for_stable_waits_for_the_tv_to_react() -> None:
    old, new = solid((0, 0, 0)), solid((200, 0, 0))
    source, clock = ScriptedSource([old, old, old, new, new]), FakeClock()
    result = wait_for_stable(
        source, interval=0.5, changed_from=signature(old), sleep=clock.sleep, clock=clock
    )
    assert result.getpixel((0, 0)) == (200, 0, 0)  # the matching old frames did not count
    assert clock.now == 2


def test_wait_for_stable_accepts_a_key_that_changed_nothing() -> None:
    old = solid((90, 90, 90))
    source, clock = ScriptedSource([old] * 100), FakeClock()
    wait_for_stable(
        source,
        interval=0.5,
        changed_from=signature(old),
        react_timeout=1.2,
        sleep=clock.sleep,
        clock=clock,
    )
    assert clock.now == 1.5  # gave the TV 1.2 s, then took the unchanged screen as settled


def test_wait_for_stable_sees_through_pauses_while_a_page_draws() -> None:
    """A Roku TV draws the home screen in bursts: background, a pause, then the tiles."""
    background, tiles = solid((0, 90, 90)), solid((200, 200, 0))
    frames = [background] * 3 + [tiles] * 5
    source, clock = ScriptedSource(frames), FakeClock()
    result = wait_for_stable(source, interval=0.25, quiet=0.8, sleep=clock.sleep, clock=clock)
    assert result.getpixel((0, 0)) == (200, 200, 0)
    assert clock.now == 1.75  # the tiles came at 0.75 s, then 0.8 s (rounded up) of quiet


def test_wait_for_stable_does_not_settle_on_black() -> None:
    black, app = solid((0, 0, 0)), solid((120, 0, 0))
    source, clock = ScriptedSource([black] * 4 + [app] * 3), FakeClock()
    result = wait_for_stable(source, interval=0.5, sleep=clock.sleep, clock=clock)
    assert result.getpixel((0, 0)) == (120, 0, 0)
