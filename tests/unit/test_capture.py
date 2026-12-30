"""Capture cards: choosing the OpenCV backend that delivers a picture (no hardware: a fake cv2)."""

import sys
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from tvpilot.video import FrameError, v4l2
from tvpilot.video.capture import DIRECT, DIRECT_TRIES, CaptureCardSource, backends
from tvpilot.video.v4l2 import FLAG_ERROR, V4L2Capture

MSMF, DSHOW, ANY = 1400, 700, 0


class FakeCapture:
    def __init__(self, behavior: str) -> None:
        # "picture", "black", "no frames", "closed", or "unusable" (V4L2: a format it cannot read)
        self.behavior = behavior
        self.readable = behavior != "unusable"
        self.size: dict[int, float] = {}
        self.released = False

    def isOpened(self) -> bool:
        return self.behavior != "closed"

    def set(self, prop: int, value: float) -> None:
        self.size[prop] = value

    def grab(self) -> bool:
        return True

    def read(self) -> tuple[bool, Any]:
        if self.behavior in ("no frames", "unusable"):
            return False, None
        value = 0 if self.behavior == "black" else 90
        return True, np.full((4, 4, 3), value, dtype=np.uint8)

    def release(self) -> None:
        self.released = True


def fake_cv2(
    monkeypatch: pytest.MonkeyPatch, behaviors: dict[int, str], *, silent_starts: int = 0
) -> list[FakeCapture]:
    opened: list[FakeCapture] = []
    silent = ["no frames"] * silent_starts  # how the device answers when first read directly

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
        COLOR_BGR2RGB=4,
        cvtColor=lambda frame, code: frame[..., ::-1],
    )
    monkeypatch.setitem(sys.modules, "cv2", module)
    # Reading the device directly (Linux) comes first; closed unless a test says otherwise, so
    # that no test opens a camera of the computer it runs on.
    direct = behaviors.get(DIRECT, "closed")

    def direct_capture(index: int, cv2: Any) -> FakeCapture:
        capture = FakeCapture(silent.pop() if silent else direct)
        if direct != "closed":
            opened.append(capture)
        return capture

    monkeypatch.setattr("tvpilot.video.capture.V4L2Capture", direct_capture)
    monkeypatch.setattr("tvpilot.video.capture.DIRECT_PAUSE", 0)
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
    assert backends(cv2) == [("V4L2", DIRECT), ("default", ANY)]
    monkeypatch.setattr(sys, "platform", "darwin")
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
    prepared: list[int] = []
    source = CaptureCardSource(0, clock=clock, prepare=prepared.append)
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
    assert prepared == [0, 0]  # its settings were put back, too


def test_linux_reads_the_device_directly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {DIRECT: "picture", ANY: "picture"})
    source = CaptureCardSource(0, clock=Clock())
    assert source.backend == "V4L2"
    assert len(opened) == 1


def test_a_silent_camera_is_started_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {DIRECT: "picture", ANY: "picture"}, silent_starts=2)
    source = CaptureCardSource(0, clock=Clock())
    assert source.backend == "V4L2"  # not OpenCV, which shows damaged frames
    assert [capture.released for capture in opened] == [True, True, False]


def test_opencv_is_not_asked_for_a_camera_that_stays_silent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {DIRECT: "no frames", ANY: "picture"})
    with pytest.raises(FrameError, match=r"\(V4L2: no frames\)"):
        CaptureCardSource(0, clock=Clock())
    assert len(opened) == DIRECT_TRIES
    assert all(capture.released for capture in opened)


def test_opencv_reads_formats_the_direct_reader_cannot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    opened = fake_cv2(monkeypatch, {DIRECT: "unusable", ANY: "picture"})
    assert CaptureCardSource(0, clock=Clock()).backend == "default"
    assert len(opened) == 2


class FakeV4L2(V4L2Capture):
    """A device with frames ready in its buffers: (first byte, bytes used, flags) each."""

    def __init__(self, frames: list[tuple[int, int, int]], pixel_format: int = v4l2.YUYV) -> None:
        super().__init__(-1, _FakeColors)
        self._fd, self._streaming = 99, True
        self._size, self._stride, self._pixel_format = (4, 2), 8, pixel_format
        self.frames = frames
        self.queued: list[int] = []

    def _ready(self, seconds: float) -> bool:
        return bool(self.frames)

    def _dequeue(self) -> tuple[int, int, int]:
        value, used, flags = self.frames.pop(0)
        self._maps = [bytearray([value] * 16)]  # type: ignore[list-item]
        return 0, used, flags

    def _queue(self, index: int) -> None:
        self.queued.append(index)


class _FakeColors:
    COLOR_YUV2BGR_YUYV = IMREAD_COLOR = 1

    @staticmethod
    def cvtColor(pixels: Any, code: int) -> Any:
        return pixels

    @staticmethod
    def imdecode(data: Any, flags: int) -> Any:
        return data


def test_frames_damaged_on_the_way_are_skipped() -> None:
    capture = FakeV4L2([(1, 16, FLAG_ERROR), (2, 10, 0), (3, 16, 0), (4, 16, 0)])
    ok, frame = capture.read()
    assert ok
    assert frame.shape == (2, 4, 2)
    assert frame.flat[0] == 3  # not the marked one, nor the one that is too short
    assert capture.damaged == 2
    assert len(capture.queued) == 3  # every buffer went back to the driver
    assert capture.read()[1].flat[0] == 4
    assert capture.read() == (False, None)


def test_compressed_frames_are_decoded() -> None:
    capture = FakeV4L2([(1, 0, 0), (7, 5, 0)], v4l2.MJPG)
    ok, data = capture.read()
    assert ok
    assert list(data) == [7] * 5


def test_grab_drops_the_frames_already_waiting() -> None:
    capture = FakeV4L2([(1, 16, 0), (2, 16, 0)])
    assert capture.grab()
    assert capture.frames == []
    capture.frames.append((3, 16, 0))
    assert capture.read()[1].flat[0] == 3


def test_a_missing_device_is_not_opened() -> None:
    capture = V4L2Capture(9999, None)
    assert not capture.isOpened()
    assert capture.read() == (False, None)
    assert not capture.grab()
    capture.release()
