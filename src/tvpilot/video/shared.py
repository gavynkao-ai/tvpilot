"""One capture loop, many readers.

Capture devices generally cannot be read from several threads at once, yet the web UI's live
view, the recorder, and the vision agent all want frames. :class:`LatestFrame` reads the source
on its own thread and hands each caller the first frame captured *after* the call, so code that
presses a key and then looks at the screen never sees a picture from before the key press.
"""

import contextlib
import threading
from types import TracebackType
from typing import Self

from PIL import Image

from tvpilot.video.frames import FrameError, FrameSource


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
            self._lock.notify_all()
        return frame

    def _run(self) -> None:
        interval = 1 / self.fps
        while not self._stop.is_set():
            # On errors keep serving the last good frame; readers see errors only at startup.
            with contextlib.suppress(FrameError):
                self._read()
            self._stop.wait(interval)
