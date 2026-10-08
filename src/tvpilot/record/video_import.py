"""Turn a video file (e.g. a phone recording of the TV) into a recording without key events."""

from pathlib import Path
from typing import Any

from PIL import Image

from tvpilot.record.recording import Recorder, Recording, RecordingError


def import_video(video: Path, root: Path, *, fps: float = 2.0) -> Recording:
    """Sample ``video`` at about ``fps`` frames per second into a new recording at ``root``."""
    try:
        import cv2  # noqa: PLC0415 - optional dependency
    except ImportError as e:
        raise RecordingError("importing videos needs OpenCV: pip install 'tvpilot[capture]'") from e

    capture: Any = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise RecordingError(f"cannot open video {video}")
    try:
        native_fps = capture.get(cv2.CAP_PROP_FPS) or 30.0
        every = max(1, round(native_fps / fps))
        recorder = Recorder(root, source_name=video.name)
        index = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if index % every == 0:
                image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                recorder.add_frame(image, index / native_fps)
            index += 1
    finally:
        capture.release()
    if index == 0:
        raise RecordingError(f"{video} has no readable frames")
    return recorder.finish(index / native_fps)
