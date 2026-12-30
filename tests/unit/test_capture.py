"""Capture cards: choosing the OpenCV backend that delivers a picture (no hardware: a fake cv2)."""

import sys
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from tvpilot.video import FrameError
from tvpilot.video.capture import CaptureCardSource, backends

MSMF, DSHOW, ANY = 1400, 700, 0


class FakeCapture:
    def __init__(self, behavior: str) -> None:
        self.behavior = behavior  # "picture", "black", "no frames", or "closed"
        self.size: dict[int, float] = {}
        self.released = False

    def isOpened(self) -> bool:
        return self.behavior != "closed"

    def set(self, prop: int, value: float) -> None:
        self.size[prop] = value

    def grab(self) -> bool:
        return True

    def read(self) -> tuple[bool, Any]:
        if self.behavior == "no frames":
            return False, None
        value = 0 if self.behavior == "black" else 90
        return True, np.full((4, 4, 3), value, dtype=np.uint8)

    def release(self) -> None:
        self.released = True


def fake_cv2(monkeypatch: pytest.MonkeyPatch, behaviors: dict[int, str]) -> list[FakeCapture]:
    opened: list[FakeCapture] = []

    def video_capture(index: int, api: int) -> FakeCapture:
        opened.append(FakeCapture(behaviors[api]))
        return opened[-1]

    module = SimpleNamespace(
        VideoCapture=video_capture,
        CAP_MSMF=MSMF,
        CAP_DSHOW=DSHOW,
        CAP_ANY=ANY,
        CAP_PROP_FRAME_WIDTH=3,
        CAP_PROP_FRAME_HEIGHT=4,
        CAP_PROP_FOURCC=6,
        VideoWriter=SimpleNamespace(fourcc=lambda *letters: "".join(letters)),
        COLOR_BGR2RGB=4,
        cvtColor=lambda frame, code: frame[..., ::-1],
    )
    monkeypatch.setitem(sys.modules, "cv2", module)
    return opened


class Clock:
    """Each reading moves time on by half a second, so probes end quickly."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 0.5
        return self.now


def test_backends_per_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    cv2 = SimpleNamespace(CAP_MSMF=MSMF, CAP_DSHOW=DSHOW, CAP_ANY=ANY)
    monkeypatch.setattr(sys, "platform", "win32")
    assert backends(cv2) == [("MSMF", MSMF), ("DSHOW", DSHOW)]
    monkeypatch.setattr(sys, "platform", "linux")
    assert backends(cv2) == [("default", ANY)]


def test_windows_skips_a_backend_with_only_black_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    opened = fake_cv2(monkeypatch, {MSMF: "black", DSHOW: "picture"})
    with CaptureCardSource(0, clock=Clock()) as source:
        assert source.backend == "DSHOW"
        assert source.capture().getpixel((0, 0)) == (90, 90, 90)
        assert opened[0].released  # the black one was let go
    assert opened[1].released
    assert opened[1].size == {3: 1280, 4: 720}


def test_first_backend_with_a_picture_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    opened = fake_cv2(monkeypatch, {MSMF: "picture", DSHOW: "picture"})
    source = CaptureCardSource(0, clock=Clock())
    assert source.backend == "MSMF"
    assert len(opened) == 1


def test_a_black_screen_is_kept_when_nothing_better_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    opened = fake_cv2(monkeypatch, {MSMF: "black", DSHOW: "no frames"})
    source = CaptureCardSource(0, clock=Clock())
    assert source.backend == "MSMF"  # the TV may really be showing black
    assert not opened[0].released
    assert opened[1].released


def test_no_working_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    fake_cv2(monkeypatch, {MSMF: "closed", DSHOW: "no frames"})
    with pytest.raises(FrameError, match=r"MSMF: cannot open; DSHOW: no frames"):
        CaptureCardSource(2, clock=Clock())


def test_linux_asks_for_compressed_frames_before_the_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {ANY: "picture"})
    CaptureCardSource(0, clock=Clock())
    assert list(opened[0].size.items()) == [(6, "MJPG"), (3, 1280), (4, 720)]


def test_lost_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {ANY: "picture"})
    source = CaptureCardSource(0, clock=Clock())
    opened[0].behavior = "no frames"
    with pytest.raises(FrameError, match="no frame"):
        source.capture()


def test_windows_turns_off_slow_msmf_transforms(monkeypatch: pytest.MonkeyPatch) -> None:
    import os  # noqa: PLC0415

    from tvpilot.video.opencv import import_cv2  # noqa: PLC0415

    name = "OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS"
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    import_cv2("test")
    assert name not in os.environ
    monkeypatch.setattr(sys, "platform", "win32")
    import_cv2("test")
    assert os.environ[name] == "0"
    monkeypatch.setenv(name, "1")  # the user's own choice wins
    import_cv2("test")
    assert os.environ[name] == "1"
    monkeypatch.setitem(sys.modules, "cv2", None)
    with pytest.raises(ImportError, match=r"test needs OpenCV: pip install 'tvpilot\[capture\]'"):
        import_cv2("test")


def test_steady_reads_skip_the_stale_frame_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {ANY: "picture"})
    grabs: list[float] = []
    clock = Clock()
    source = CaptureCardSource(0, clock=clock)

    def grab() -> bool:
        grabs.append(clock.now)
        return True

    opened[0].grab = grab  # type: ignore[method-assign]
    clock.now += 10  # after a pause: the buffered frame is dropped
    source.capture()
    assert len(grabs) == 1
    clock.now -= 0.5 * 2  # the next reads come right away (each clock reading adds 0.5)
    source.capture()
    assert len(grabs) == 1


def test_a_device_that_dropped_off_is_opened_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    behaviors = {ANY: "picture"}
    opened = fake_cv2(monkeypatch, behaviors)
    clock = Clock()
    source = CaptureCardSource(0, clock=clock)
    opened[0].behavior = "no frames"  # the old handle never delivers again
    behaviors[ANY] = "closed"  # and the device is gone for a while
    with pytest.raises(FrameError, match="no frame"):
        source.capture()  # a short dropout is not reopened yet
    assert len(opened) == 1
    clock.now += 3
    with pytest.raises(FrameError, match="reopening failed"):
        source.capture()
    assert opened[0].released
    assert len(opened) == 2
    clock.now += 1  # too soon to try again
    with pytest.raises(FrameError, match="no frame"):
        source.capture()
    assert len(opened) == 2
    behaviors[ANY] = "picture"  # plugged back in
    clock.now += 5
    with pytest.raises(FrameError):
        source.capture()  # this read failed; the device is opened again for the next one
    assert len(opened) == 3
    assert source.capture().getpixel((0, 0)) == (90, 90, 90)
