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
