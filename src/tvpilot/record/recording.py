"""Recordings: what the screen showed and which keys were pressed, on one timeline.

A recording is a directory::

    recording.json      metadata, key events, and the frame index
    frames/000001.jpg   one JPEG per *change* of the screen (unchanged frames are not stored)
"""

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, ValidationError

from tvpilot.video.frames import (
    CHANGE_THRESHOLD,
    FrameError,
    FrameSource,
    difference,
    encode_jpeg,
    signature,
)

METADATA_FILE = "recording.json"
FRAMES_DIR = "frames"


class RecordingError(Exception):
    """A recording could not be created, read, or written."""


class KeyEvent(BaseModel):
    t: float  # seconds since the recording started
    key: str


class FrameRecord(BaseModel):
    t: float
    file: str  # relative to the recording directory


class RecordingMeta(BaseModel):
    version: Literal[1] = 1
    source: str = ""  # device address, or the imported video's file name
    started: datetime
    duration: float = 0.0
    events: list[KeyEvent] = []
    frames: list[FrameRecord] = []


class Recording:
    def __init__(self, root: Path, meta: RecordingMeta) -> None:
        self.root = root
        self.meta = meta

    @property
    def events(self) -> list[KeyEvent]:
        return self.meta.events

    @property
    def frames(self) -> list[FrameRecord]:
        return self.meta.frames

    @property
    def duration(self) -> float:
        return self.meta.duration

    @property
    def name(self) -> str:
        return self.root.name

    @classmethod
    def load(cls, root: Path) -> "Recording":
        path = root / METADATA_FILE
        try:
            meta = RecordingMeta.model_validate_json(path.read_text(encoding="utf-8"))
        except OSError as e:
            raise RecordingError(f"{root}: not a recording ({e.strerror})") from e
        except ValidationError as e:
            raise RecordingError(f"{path}: invalid recording file") from e
        return cls(root, meta)

    def save(self) -> None:
        (self.root / METADATA_FILE).write_text(self.meta.model_dump_json(indent=2), "utf-8")

    def load_image(self, frame: FrameRecord) -> Image.Image:
        with Image.open(self.root / frame.file) as image:
            return image.convert("RGB")


class Recorder:
    """Stores screen changes and key presses into a new recording directory.

    Call :meth:`start` to capture frames from ``source`` in a background thread, log keys with
    :meth:`log_key` as they are pressed, and :meth:`stop` to finish. Frames can also be fed in
    directly with :meth:`add_frame` (e.g. when importing a video).
    """

    def __init__(
        self,
        root: Path,
        source: FrameSource | None = None,
        *,
        source_name: str = "",
        fps: float = 4.0,
        max_width: int = 960,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if root.exists() and any(root.iterdir()):
            raise RecordingError(f"{root} already exists and is not empty")
        (root / FRAMES_DIR).mkdir(parents=True, exist_ok=True)
        self.recording = Recording(
            root, RecordingMeta(source=source_name, started=datetime.now(UTC))
        )
        self.source = source
        self.fps = fps
        self.max_width = max_width
        self._clock = clock
        self._start = clock()
        self._last_signature: Image.Image | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.frame_errors = 0

    def elapsed(self) -> float:
        return self._clock() - self._start

    def start(self) -> None:
        self._start = self._clock()
        if self.source is not None:
            self.capture()
            self._thread = threading.Thread(target=self._run, name="tvpilot-recorder", daemon=True)
            self._thread.start()

    def log_key(self, key: str) -> None:
        with self._lock:
            self.recording.meta.events.append(KeyEvent(t=round(self.elapsed(), 3), key=key))

    def capture(self) -> bool:
        """Grab one frame from the source; store it if the screen changed."""
        if self.source is None:
            return False
        try:
            image = self.source.capture()
        except FrameError:
            self.frame_errors += 1
            return False
        return self.add_frame(image, self.elapsed())

    def add_frame(self, image: Image.Image, t: float) -> bool:
        """Store ``image`` at time ``t`` unless it looks the same as the last stored frame."""
        current = signature(image)
        with self._lock:
            if (
                self._last_signature is not None
                and difference(self._last_signature, current) < CHANGE_THRESHOLD
            ):
                return False
            self._last_signature = current
            frames = self.recording.meta.frames
            name = f"{FRAMES_DIR}/{len(frames) + 1:06d}.jpg"
            jpeg = encode_jpeg(image, max_width=self.max_width, quality=80)
            (self.recording.root / name).write_bytes(jpeg)
            frames.append(FrameRecord(t=round(t, 3), file=name))
            return True

    def stop(self) -> Recording:
        if self._thread is not None:
            self._stop.set()
            self._thread.join()
            self._thread = None
            self.capture()  # the final state of the screen
        return self.finish(self.elapsed())

    def finish(self, duration: float) -> Recording:
        self.recording.meta.duration = round(duration, 3)
        self.recording.save()
        return self.recording

    def _run(self) -> None:
        interval = 1 / self.fps
        while not self._stop.wait(interval):
            self.capture()
