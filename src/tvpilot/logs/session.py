"""A live log session: reads a transport on its own thread, keeps the lines, and reconnects.

Readers (the web UI, the runner, ``tvpilot logs``) follow a session with a cursor, the id of the
next line they want, the same way the web UI follows job events.

Text that has no newline yet (a prompt, what is being typed) is the session's *partial* line; a
terminal view shows it as it changes (see :meth:`LogSession.follow`). It becomes a line of its
own once the console has been quiet for a moment and nobody is typing, marked ``open`` because
the console may still add to it.
"""

import codecs
import collections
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

from tvpilot.logs.terminal import Rendered, render_line
from tvpilot.logs.transports import LogError, Transport

MAX_LINES = 20_000
READ_TIMEOUT = 0.2
PARTIAL_LINE_DELAY = 0.5  # keep text without a newline (such as a shell prompt) after this long
TYPING_PAUSE = 3.0  # ...but not while someone types into the console, so the line stays whole
RETRY_DELAY = 2.0
RAW_KEEP = 256 * 1024  # bytes kept as received, for a hex view
MAX_FILE_BYTES = 100 * 1024 * 1024  # a log file this big continues in a new one
NEWLINES = {"cr": b"\r", "lf": b"\n", "crlf": b"\r\n"}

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
    spans: tuple[tuple[str, str], ...] = ()  # colored pieces (text, SGR style), if any
    open: bool = False  # the console had not ended the line yet: what follows continues it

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
        data: dict[str, Any] = {
            "id": self.id,
            "time": self.time,
            "text": self.text,
            "kind": self.kind.value,
        }
        if self.spans:
            data["spans"] = [list(span) for span in self.spans]
        if self.open:
            data["open"] = True
        return data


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
        self._revision = 0  # changes whenever the partial line does
        self._last_write = -float("inf")  # when bytes were last typed into the console
        self.newline: bytes = transport.newline  # what Enter sends (see set_newline)
        self._file: IO[str] | None = None
        self._file_lock = threading.Lock()
        self._file_part = 1
        self._raw: collections.deque[bytes] = collections.deque()  # the last bytes received
        self._raw_kept = 0  # bytes in ``_raw``
        self._raw_total = 0  # bytes received since the session started

    # --- life cycle ---------------------------------------------------------------------------

    def start(self) -> Self:
        if self.log_file is not None:
            self.start_file(self.log_file)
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
        self.stop_file()

    # --- saving to a file ---------------------------------------------------------------------

    def start_file(self, path: Path) -> None:
        """Append every line from now on to ``path`` (and to ``path-2`` and so on once a file
        reaches ``MAX_FILE_BYTES``), with times, like a terminal's log."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._file_lock:
            if self._file is not None:
                self._file.close()
            self.log_file = path
            self._file_part = 1
            self._file = path.open("a", encoding="utf-8")

    def stop_file(self) -> None:
        with self._file_lock:
            if self._file is not None:
                self._file.close()
            self._file = None

    @property
    def saving_to(self) -> Path | None:
        """The file lines are being written to now, if any."""
        with self._file_lock:
            return Path(self._file.name) if self._file is not None else None

    def _write_file(self, line: LogLine) -> None:
        with self._file_lock:
            if self._file is None:
                return
            self._file.write(line.format() + "\n")
            self._file.flush()
            if self._file.tell() >= MAX_FILE_BYTES and self.log_file is not None:
                self._file.close()
                self._file_part += 1
                base = self.log_file
                self._file = base.with_name(f"{base.stem}-{self._file_part}{base.suffix}").open(
                    "a", encoding="utf-8"
                )

    # --- raw bytes ----------------------------------------------------------------------------

    def raw(self, limit: int = RAW_KEEP) -> tuple[bytes, int]:
        """The last ``limit`` bytes received, as they came, and the offset of the first one
        (how many bytes came before it since the session started)."""
        with self._changed:
            data = b"".join(self._raw)[-limit:] if limit > 0 else b""
            return data, self._raw_total - len(data)

    def _keep_raw(self, data: bytes) -> None:
        with self._changed:
            self._raw.append(data)
            self._raw_kept += len(data)
            self._raw_total += len(data)
            while self._raw_kept - len(self._raw[0]) >= RAW_KEEP:
                self._raw_kept -= len(self._raw.popleft())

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

    def follow(
        self, cursor: int, revision: int, *, timeout: float = 0.0
    ) -> tuple[list[LogLine], Rendered, int]:
        """Lines with ``id >= cursor``, the partial line, and its revision; waits up to
        ``timeout`` seconds for a new line or for the partial line to change from ``revision``.
        """
        with self._changed:
            self._changed.wait_for(
                lambda: (
                    self._base + len(self._lines) > cursor
                    or self._revision != revision
                    or self._stop.is_set()
                ),
                timeout,
            )
            lines = self._lines[max(0, cursor - self._base) :]
            return lines, render_line(self._partial), self._revision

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
        self.transport.write(command.encode() + self.newline)
        self._add(command, LineKind.TX)

    def write(self, data: bytes) -> None:
        """Send bytes as typed, such as one key in a terminal view (Ctrl+C is ``b"\\x03"``).

        Nothing is added to the history: the console's echo shows what was typed.

        Raises:
            LogError: if the session is not connected.
        """
        if self.status is not SessionStatus.CONNECTED:
            raise LogError(f"{self.name} is not connected")
        self._last_write = self._clock()
        self.transport.write(data)

    def set_newline(self, name: str) -> None:
        """What Enter sends: ``"cr"``, ``"lf"``, or ``"crlf"``."""
        if name not in NEWLINES:
            raise LogError(f"unknown newline {name!r}: use cr, lf, or crlf")
        self.newline = NEWLINES[name]

    @property
    def newline_name(self) -> str:
        return next((name for name, value in NEWLINES.items() if value == self.newline), "")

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
                self._keep_raw(data)
                self._feed(self._decoder.decode(data))
            elif (
                self._partial
                and self._clock() - self._partial_since >= PARTIAL_LINE_DELAY
                and self._clock() - self._last_write >= TYPING_PAUSE
            ):
                self._flush_partial(open_line=True)

    def _feed(self, text: str) -> None:
        if not text:
            return
        if not self._partial:
            self._partial_since = self._clock()
        *complete, partial = (self._partial + text).split("\n")
        for line in complete:
            rendered = render_line(line)
            self._add(rendered.text, LineKind.RX, rendered.spans)
        if complete and partial:
            self._partial_since = self._clock()
        with self._changed:
            self._partial = partial
            self._revision += 1
            self._changed.notify_all()

    def _flush_partial(self, *, open_line: bool = False) -> None:
        rendered = render_line(self._partial)
        with self._changed:
            self._partial = ""
            self._revision += 1
        if rendered.text.strip():
            self._add(rendered.text, LineKind.RX, rendered.spans, open_line=open_line)

    def _add(
        self,
        text: str,
        kind: LineKind,
        spans: tuple[tuple[str, str], ...] = (),
        *,
        open_line: bool = False,
    ) -> None:
        with self._changed:
            line = LogLine(
                self._base + len(self._lines),
                self._clock(),
                text,
                kind,
                self.name,
                spans,
                open_line,
            )
            self._lines.append(line)
            if len(self._lines) > self.max_lines:
                drop = len(self._lines) - self.max_lines + self.max_lines // 10
                del self._lines[:drop]
                self._base += drop
            self._changed.notify_all()
        self._write_file(line)

    def _set_status(self, status: SessionStatus) -> None:
        with self._changed:
            self.status = status
            self._changed.notify_all()
