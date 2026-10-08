"""A live log session: reads a transport on its own thread, keeps the lines, and reconnects.

Readers (the web UI, the runner, ``tvpilot logs``) follow a session with a cursor, the id of the
next line they want, the same way the web UI follows job events.
"""

import codecs
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Self

from tvpilot.logs.transports import LogError, Transport

MAX_LINES = 20_000
READ_TIMEOUT = 0.2
PARTIAL_LINE_DELAY = 0.5  # show text without a newline (such as a shell prompt) after this long
RETRY_DELAY = 2.0

# Terminal escape sequences (colors, cursor movement) and other control characters, which logs
# from consoles are full of but which mean nothing on a web page or in a report.
_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class LineKind(StrEnum):
    RX = "rx"  # received from the device
    TX = "tx"  # a command we sent
    INFO = "info"  # a note from TVPilot, such as "connected"


class SessionStatus(StrEnum):
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    CLOSED = "closed"


@dataclass(frozen=True)
class LogLine:
    id: int
    time: float  # seconds since the epoch
    text: str
    kind: LineKind = LineKind.RX
    source: str = ""  # the session's name

    def format(self, *, timestamps: bool = True, source: bool = False) -> str:
        prefix = {LineKind.RX: "", LineKind.TX: "> ", LineKind.INFO: "-- "}[self.kind]
        parts = []
        if timestamps:
            parts.append(datetime.fromtimestamp(self.time).strftime("[%H:%M:%S.%f")[:-3] + "]")
        if source and self.source:
            parts.append(f"[{self.source}]")
        parts.append(prefix + self.text)
        return " ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "time": self.time, "text": self.text, "kind": self.kind.value}


def clean(text: str) -> str:
    """One line of console output as plain text."""
    text = text.rstrip("\r")
    if "\r" in text:  # a carriage return redraws the line: keep what was drawn last
        text = text.rsplit("\r", 1)[1]
    return _CONTROL.sub("", _ESCAPES.sub("", text))


class LogSession:
    """Follows one log source until closed. Thread-safe."""

    def __init__(
        self,
        transport: Transport,
        *,
        name: str | None = None,
        max_lines: int = MAX_LINES,
        reconnect: bool = True,
        retry_delay: float = RETRY_DELAY,
        log_file: Path | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.transport = transport
        self.name = name or transport.label
        self.max_lines = max_lines
        self.reconnect = reconnect
        self.retry_delay = retry_delay
        self.log_file = log_file
        self.status = SessionStatus.CONNECTING
        self.error = ""  # why the last connection attempt failed or ended
        self._clock = clock
        self._lines: list[LogLine] = []
        self._base = 0  # id of ``self._lines[0]``
        self._changed = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._partial = ""
        self._partial_since = 0.0
        self._file: IO[str] | None = None

    # --- life cycle ---------------------------------------------------------------------------

    def start(self) -> Self:
        if self.log_file is not None:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            self._file = self.log_file.open("a", encoding="utf-8")
        self._thread = threading.Thread(target=self._run, name=f"tvpilot-log-{self.name}")
        self._thread.daemon = True
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        self.transport.close()
        self._set_status(SessionStatus.CLOSED)
        if self._file is not None:
            self._file.close()
            self._file = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def wait_connected(self, timeout: float) -> bool:
        """Wait for the first connection attempt to finish; True if it connected."""
        with self._changed:
            self._changed.wait_for(lambda: self.status is not SessionStatus.CONNECTING, timeout)
            return self.status is SessionStatus.CONNECTED

    # --- reading ------------------------------------------------------------------------------

    @property
    def next_id(self) -> int:
        """The id the next line will get: a cursor for "everything from now on"."""
        with self._changed:
            return self._base + len(self._lines)

    @property
    def first_id(self) -> int:
        """The oldest line still kept."""
        with self._changed:
            return self._base

    def lines_since(self, cursor: int, *, timeout: float = 0.0) -> list[LogLine]:
        """Lines with ``id >= cursor``, waiting up to ``timeout`` seconds for one to arrive."""
        with self._changed:
            self._changed.wait_for(
                lambda: self._base + len(self._lines) > cursor or self._stop.is_set(), timeout
            )
            return self._lines[max(0, cursor - self._base) :]

    def text(self, *, timestamps: bool = True) -> str:
        with self._changed:
            lines = list(self._lines)
        return "".join(line.format(timestamps=timestamps) + "\n" for line in lines)

    def clear(self) -> None:
        """Forget the lines kept so far (ids keep counting up)."""
        with self._changed:
            self._base += len(self._lines)
            self._lines = []
            self._changed.notify_all()

    # --- writing ------------------------------------------------------------------------------

    def send(self, command: str) -> None:
        """Send a command line to the console.

        Raises:
            LogError: if the session is not connected.
        """
        if self.status is not SessionStatus.CONNECTED:
            raise LogError(f"{self.name} is not connected")
        self.transport.write(command.encode() + self.transport.newline)
        self._add(command, LineKind.TX)

    # --- internals ----------------------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.transport.open()
            except LogError as e:
                self.error = str(e)
                self._add(f"cannot connect: {e}", LineKind.INFO)
            else:
                self.error = ""
                self._set_status(SessionStatus.CONNECTED)
                self._add(f"connected to {self.transport.label}", LineKind.INFO)
                self._read_until_closed()
                self.transport.close()
            if self._stop.is_set() or not self.reconnect:
                break
            self._set_status(SessionStatus.RECONNECTING)
            self._stop.wait(self.retry_delay)
        self._set_status(SessionStatus.CLOSED)

    def _read_until_closed(self) -> None:
        while not self._stop.is_set():
            try:
                data = self.transport.read(READ_TIMEOUT)
            except LogError as e:
                self._flush_partial()
                if not self._stop.is_set():
                    self.error = str(e)
                    self._add(f"disconnected: {e}", LineKind.INFO)
                return
            if data:
                self._feed(self._decoder.decode(data))
            elif self._partial and self._clock() - self._partial_since >= PARTIAL_LINE_DELAY:
                self._flush_partial()

    def _feed(self, text: str) -> None:
        if not text:
            return
        if not self._partial:
            self._partial_since = self._clock()
        *complete, self._partial = (self._partial + text).split("\n")
        for line in complete:
            self._add(clean(line), LineKind.RX)
        if complete and self._partial:
            self._partial_since = self._clock()

    def _flush_partial(self) -> None:
        text = clean(self._partial)
        self._partial = ""
        if text.strip():
            self._add(text, LineKind.RX)

    def _add(self, text: str, kind: LineKind) -> None:
        with self._changed:
            line = LogLine(self._base + len(self._lines), self._clock(), text, kind, self.name)
            self._lines.append(line)
            if len(self._lines) > self.max_lines:
                drop = len(self._lines) - self.max_lines + self.max_lines // 10
                del self._lines[:drop]
                self._base += drop
            if self._file is not None:
                self._file.write(line.format() + "\n")
                self._file.flush()
            self._changed.notify_all()

    def _set_status(self, status: SessionStatus) -> None:
        with self._changed:
            self.status = status
            self._changed.notify_all()
