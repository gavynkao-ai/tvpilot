"""One capture loop, many readers.

Capture devices generally cannot be read from several threads at once, yet the web UI's live
view, the recorder, and the vision agent all want frames. :class:`LatestFrame` reads the source
on its own thread and hands each caller the first frame captured *after* the call, so code that
presses a key and then looks at the screen never sees a picture from before the key press.
"""

import collections
import contextlib
import threading
import time
from types import TracebackType
from typing import Self

from PIL import Image

from tvpilot.video.frames import FrameError, FrameSource

MIN_WAIT = 0.005  # seconds; shorter waits between reads are skipped
RATE_WINDOW = 60  # frames the measured rate is averaged over


class LatestFrame:
    def __init__(self, source: FrameSource, *, fps: float = 10.0) -> None:
        self.source = source
        self.fps = fps
        self._frame: Image.Image | None = None
        self._frame_number = 0  # increases with every frame captured
        self._error: FrameError | None = None
        self._lock = threading.Condition()
        self._read_lock = threading.Lock()  # serializes reads of ``source``
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._times: collections.deque[float] = collections.deque(maxlen=RATE_WINDOW)

    @property
    def rate(self) -> float:
        """Frames read per second, recently (0 until a few have been read)."""
        with self._lock:
            times = list(self._times)
        if len(times) < 2 or times[-1] == times[0]:  # noqa: PLR2004
            return 0.0
        return (len(times) - 1) / (times[-1] - times[0])

    def start(self) -> Self:
        self._thread = threading.Thread(target=self._run, name="tvpilot-frames", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join()
            self._thread = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    def capture(self) -> Image.Image:
        """A frame captured after this call started (waits at most about two frame periods)."""
        if self._thread is None:
            return self._read()
        with self._lock:
            # A capture already in progress may have started before this call, so wait for
            # the one after it.
            wanted = self._frame_number + 2
            self._lock.wait_for(lambda: self._frame_number >= wanted, timeout=3 / self.fps)
            frame = self._frame
        return frame if frame is not None else self._read()

    @property
    def frame_number(self) -> int:
        with self._lock:
            return self._frame_number

    def newer(self, number: int, *, timeout: float = 1.0) -> tuple[int, Image.Image]:
        """The first frame after frame ``number`` (or the latest, after ``timeout`` seconds),
        with its number: lets a live view send each frame once instead of repeating one."""
        if self._thread is None:
            image = self._read()
            return self.frame_number, image
        with self._lock:
            self._lock.wait_for(lambda: self._frame_number > number, timeout=timeout)
            current, frame = self._frame_number, self._frame
        return current, frame if frame is not None else self._read()

    def latest(self) -> Image.Image:
        """The newest frame without waiting: fine for live preview, not after a key press."""
        with self._lock:
            frame = self._frame
        return frame if frame is not None else self._read()

    def _read(self) -> Image.Image:
        with self._read_lock:
            try:
                frame = self.source.capture()
            except FrameError as e:
                with self._lock:
                    self._error = e
                raise
        with self._lock:
            self._frame, self._error = frame, None
            self._frame_number += 1
            self._times.append(time.monotonic())
            self._lock.notify_all()
        return frame

    def _run(self) -> None:
        interval = 1 / self.fps
        while not self._stop.is_set():
            started = time.monotonic()
            # On errors keep serving the last good frame; readers see errors only at startup.
            with contextlib.suppress(FrameError):
                self._read()
            # Reading a capture card takes most of a frame period itself: wait only the rest,
            # and not at all when the rest is tiny. On Windows any wait lasts at least a 15.6 ms
            # timer tick, which would cost a capture card running at 30 fps every other frame.
            rest = interval - (time.monotonic() - started)
            if rest > MIN_WAIT:
                self._stop.wait(rest)
