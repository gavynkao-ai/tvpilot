import json
import time
from pathlib import Path

import pytest
from PIL import Image

from tvpilot.devices import DeviceError, RokuDevice
from tvpilot.devices.simulator import SimulatedTV
from tvpilot.record import (
    FrameRecord,
    Recorder,
    Recording,
    RecordingError,
    import_video,
    select_keyframes,
)
from tvpilot.record.interactive import HELP, run_session
from tvpilot.video import FrameError, SimulatorFrameSource


class FakeClock:
    def __init__(self) -> None:
        self.now = 50.0

    def __call__(self) -> float:
        return self.now


def solid(level: int) -> Image.Image:
    return Image.new("RGB", (320, 180), (level, level, level))


# --- Recorder -----------------------------------------------------------------------------


def test_stores_only_changes_and_round_trips(tmp_path: Path) -> None:
    clock = FakeClock()
    recorder = Recorder(tmp_path / "rec", source_name="sim", clock=clock)
    assert recorder.add_frame(solid(0), 0.0)
    assert not recorder.add_frame(solid(0), 0.5)  # unchanged
    assert recorder.add_frame(solid(200), 1.0)
    clock.now += 1.25
    recorder.log_key("Down")
    recording = recorder.finish(2.0)

    loaded = Recording.load(tmp_path / "rec")
    assert loaded.name == "rec"
    assert loaded.meta.source == "sim"
    assert loaded.duration == 2.0
    assert [(e.t, e.key) for e in loaded.events] == [(1.25, "Down")]
    assert [f.file for f in loaded.frames] == ["frames/000001.jpg", "frames/000002.jpg"]
    pixel = loaded.load_image(loaded.frames[1]).getpixel((5, 5))
    assert isinstance(pixel, tuple)
    assert pixel[0] > 150
    assert recording.meta == loaded.meta


def test_refuses_non_empty_directory(tmp_path: Path) -> None:
    (tmp_path / "rec").mkdir()
    (tmp_path / "rec" / "x").write_text("x")
    with pytest.raises(RecordingError, match="not empty"):
        Recorder(tmp_path / "rec")


def test_load_errors(tmp_path: Path) -> None:
    with pytest.raises(RecordingError, match="not a recording"):
        Recording.load(tmp_path)
    (tmp_path / "recording.json").write_text(json.dumps({"version": 9}))
    with pytest.raises(RecordingError, match="invalid recording file"):
        Recording.load(tmp_path)


def test_background_capture_from_simulator(tmp_path: Path, tv: SimulatedTV) -> None:
    recorder = Recorder(tmp_path / "rec", SimulatorFrameSource(tv), fps=50)
    recorder.start()
    time.sleep(0.1)
    tv.press("Right")
    recorder.log_key("Right")
    time.sleep(0.1)
    recording = recorder.stop()
    assert len(recording.frames) == 2  # the start screen and the focus change
    assert recording.frames[0].t <= recording.events[0].t <= recording.frames[1].t
    assert recording.duration >= 0.2


def test_capture_errors_are_counted(tmp_path: Path) -> None:
    class Broken:
        def capture(self) -> Image.Image:
            raise FrameError("no signal")

    recorder = Recorder(tmp_path / "rec", Broken())
    assert not recorder.capture()
    assert recorder.frame_errors == 1
    assert not Recorder(tmp_path / "keys-only").capture()


# --- keyframes ----------------------------------------------------------------------------


def frames_at(*times: float) -> list[FrameRecord]:
    return [FrameRecord(t=t, file=f"{i}.jpg") for i, t in enumerate(times)]


def test_keyframes_drop_transitions() -> None:
    frames = frames_at(0.0, 2.0, 2.1, 2.2, 3.0, 3.1)
    assert [f.t for f in select_keyframes(frames)] == [0.0, 2.2, 3.1]


def test_keyframes_are_thinned_evenly() -> None:
    frames = frames_at(*range(10))
    assert [f.t for f in select_keyframes(frames, max_frames=4)] == [0, 3, 6, 9]
    assert [f.t for f in select_keyframes(frames, max_frames=1)] == [9]
    assert select_keyframes([]) == []


# --- interactive session ------------------------------------------------------------------


def test_session_forwards_and_logs_keys(tmp_path: Path, roku: RokuDevice, tv: SimulatedTV) -> None:
    keys = iter(["\x1b[C", "\xe0P", "\r", "x", "t", "t", "q"])
    texts = iter(["hi", ""])
    echoed: list[str] = []
    recorder = Recorder(tmp_path / "rec")
    sent = run_session(
        roku,
        recorder,
        read_key=lambda: next(keys),
        read_text=lambda: next(texts),
        echo=echoed.append,
        describe=tv.describe,
    )
    assert sent == 5
    assert [e.key for e in recorder.recording.events] == [
        "Right",
        "Down",
        "Select",
        "Lit_h",
        "Lit_i",
    ]
    assert tv.screen.value == "settings"  # Right, Down lands on the Settings tile
    assert tv.typed_text == "hi"
    assert (
        echoed[0] == "Right  →  Home screen. Tiles: StreamFlix, TubeView, MusicBox, "
        "NewsNow, Settings. Focused: TubeView."
    )
    assert echoed[3] == f"(unmapped key 'x')  {HELP}"
    assert echoed[4].startswith("type 'hi'")


def test_session_reports_device_errors(tmp_path: Path) -> None:
    class Unplugged:
        def press(self, key: str) -> None:
            raise DeviceError("cannot reach Roku")

    echoed: list[str] = []
    keys = iter(["h", "\x03"])
    recorder = Recorder(tmp_path / "rec")
    sent = run_session(
        Unplugged(),  # type: ignore[arg-type]
        recorder,
        read_key=lambda: next(keys),
        read_text=str,
        echo=echoed.append,
    )
    assert sent == 0
    assert echoed == ["error: cannot reach Roku"]
    assert recorder.recording.events == []


# --- video import -------------------------------------------------------------------------


def write_video(path: Path, colors: list[int], fps: int = 10) -> None:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"mp4v"), fps, (160, 90))
    for level in colors:
        writer.write(np.full((90, 160, 3), level, dtype=np.uint8))
    writer.release()


def test_import_video(tmp_path: Path) -> None:
    video = tmp_path / "session.mp4"
    write_video(video, [0] * 10 + [200] * 10 + [90] * 10)  # three 1-second scenes
    recording = import_video(video, tmp_path / "rec", fps=2)
    assert recording.meta.source == "session.mp4"
    assert recording.events == []
    assert [f.t for f in recording.frames] == [0.0, 1.0, 2.0]
    assert recording.duration == pytest.approx(3.0)


def test_import_unreadable_video(tmp_path: Path) -> None:
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    with pytest.raises(RecordingError, match=r"cannot open video|no readable frames"):
        import_video(bad, tmp_path / "rec")
