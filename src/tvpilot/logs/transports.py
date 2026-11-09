"""Byte streams from a TV's debug consoles: a serial port (UART), Telnet, or SSH.

A transport only moves bytes. :class:`~tvpilot.logs.session.LogSession` turns them into
lines, keeps the history, and reconnects when the connection drops.
"""

import socket
import threading
from dataclasses import dataclass
from typing import Any, Protocol

CONNECT_TIMEOUT = 5.0


class LogError(Exception):
    """A log source could not be opened, or the connection was lost."""


class Transport(Protocol):
    """A bidirectional byte stream. ``read`` and ``write`` may be called from different threads."""

    @property
    def label(self) -> str:
        """Where the bytes come from, for display (never contains a password)."""
        ...

    @property
    def newline(self) -> bytes:
        """What to send after a command line."""
        ...

    def open(self) -> None: ...

    def read(self, timeout: float) -> bytes:
        """Return the bytes available within ``timeout`` seconds (``b""`` if none).

        Raises:
            LogError: if the connection is closed or broken.
        """
        ...

    def write(self, data: bytes) -> None: ...

    def close(self) -> None: ...


PARITIES = {"N": "none", "E": "even", "O": "odd", "M": "mark", "S": "space"}
STOP_BITS = (1.0, 1.5, 2.0)
DATA_BITS = (5, 6, 7, 8)
FLOW_CONTROLS = ("none", "rtscts", "xonxoff", "dsrdtr")
MAX_BAUD = 12_000_000


@dataclass(frozen=True)
class SerialSettings:
    """How a UART is framed: 115200 8N1 without flow control unless the board says otherwise."""

    baud: int = 115200
    bits: int = 8
    parity: str = "N"  # N, E, O, M, or S
    stop: float = 1.0
    flow: str = "none"  # none, rtscts (hardware), xonxoff (software), or dsrdtr

    def __post_init__(self) -> None:
        if not 0 < self.baud <= MAX_BAUD:
            raise LogError(f"invalid baud rate {self.baud}")
        if self.bits not in DATA_BITS:
            raise LogError(f"data bits must be 5, 6, 7, or 8, not {self.bits}")
        if self.parity not in PARITIES:
            raise LogError(f"parity must be N, E, O, M, or S, not {self.parity!r}")
        if self.stop not in STOP_BITS:
            raise LogError(f"stop bits must be 1, 1.5, or 2, not {self.stop}")
        if self.flow not in FLOW_CONTROLS:
            raise LogError(f"flow control must be {', '.join(FLOW_CONTROLS)}, not {self.flow!r}")

    @property
    def frame(self) -> str:
        """``8N1``, ``7E1.5``: data bits, parity, and stop bits, the way terminals write it."""
        return f"{self.bits}{self.parity}{self.stop:g}"

    def pyserial(self) -> dict[str, Any]:
        """Keyword arguments (and attributes) for a pyserial port."""
        return {
            "baudrate": self.baud,
            "bytesize": self.bits,
            "parity": self.parity,
            "stopbits": self.stop if self.stop == 1.5 else int(self.stop),  # noqa: PLR2004
            "rtscts": self.flow == "rtscts",
            "xonxoff": self.flow == "xonxoff",
            "dsrdtr": self.flow == "dsrdtr",
        }


class SerialTransport:
    """A UART console through pyserial (optional extra: ``pip install 'tvpilot[serial]'``).

    ``port`` is a device name (``/dev/ttyUSB0``, ``COM3``) or any pyserial URL such as
    ``loop://`` or ``rfc2217://host:port``. Besides bytes, a UART has controls: the framing can
    change while it is open (:meth:`configure`), a break resets or interrupts many boards
    (:meth:`send_break`), and the DTR and RTS lines often wire to a board's reset and boot pins
    (:meth:`set_lines`).
    """

    newline = b"\r"  # what the Enter key sends on a terminal; bootloaders expect it too

    def __init__(
        self, port: str, baud: int = 115200, *, settings: SerialSettings | None = None
    ) -> None:
        self.port = port
        self.settings = settings or SerialSettings(baud=baud)
        self._serial: Any = None
        self._lock = threading.Lock()  # control changes come from other threads than reads

    @property
    def baud(self) -> int:
        return self.settings.baud

    @property
    def label(self) -> str:
        extra = "" if self.settings.frame == "8N1" else f" {self.settings.frame}"
        if self.settings.flow != "none":
            extra += f" {self.settings.flow}"
        return f"serial {self.port} @ {self.baud}{extra}"

    def open(self) -> None:
        try:
            import serial  # noqa: PLC0415 - optional dependency
        except ImportError as e:
            raise LogError("serial ports need pyserial: pip install 'tvpilot[serial]'") from e
        try:
            self._serial = serial.serial_for_url(self.port, timeout=0.2, **self.settings.pyserial())
        except (serial.SerialException, ValueError) as e:
            raise LogError(f"cannot open {self.port}: {e}") from e

    def configure(self, settings: SerialSettings) -> None:
        """Use new settings, at once if the port is open (and again whenever it reopens)."""
        with self._lock:
            if self._serial is not None:
                try:
                    for name, value in settings.pyserial().items():
                        setattr(self._serial, name, value)
                except (OSError, ValueError) as e:
                    raise LogError(f"{self.port}: cannot change the settings: {e}") from e
            self.settings = settings

    def send_break(self, duration: float = 0.25) -> None:
        """Hold the line low for ``duration`` seconds (a "break", like Tera Term's Alt+B)."""
        port = self._require_open()
        try:
            port.send_break(duration=duration)
        except (OSError, ValueError) as e:
            raise LogError(f"{self.port}: cannot send a break: {e}") from e

    def set_lines(self, *, dtr: bool | None = None, rts: bool | None = None) -> None:
        port = self._require_open()
        with self._lock:
            try:
                if dtr is not None:
                    port.dtr = dtr
                if rts is not None:
                    port.rts = rts
            except (OSError, ValueError) as e:
                raise LogError(f"{self.port}: cannot set DTR/RTS: {e}") from e

    def lines(self) -> dict[str, bool | None]:
        """The control lines: DTR and RTS as set here, CTS, DSR, RI, and CD as the board drives
        them (None where the port cannot tell)."""
        port = self._require_open()
        status: dict[str, bool | None] = {"dtr": port.dtr, "rts": port.rts}
        for name in ("cts", "dsr", "ri", "cd"):
            try:
                status[name] = bool(getattr(port, name))
            except (OSError, ValueError, NotImplementedError, AttributeError):
                status[name] = None
        return status

    def read(self, timeout: float) -> bytes:
        port = self._require_open()
        try:
            if port.timeout != timeout:  # on Windows each change reconfigures the port
                port.timeout = timeout
            data: bytes = port.read(max(1, port.in_waiting))
        except OSError as e:  # including serial.SerialException
            raise LogError(f"{self.port}: {e}") from e
        return data

    def write(self, data: bytes) -> None:
        port = self._require_open()
        try:
            port.write(data)
        except OSError as e:
            raise LogError(f"{self.port}: {e}") from e

    def close(self) -> None:
        if self._serial is not None:
            self._serial.close()
            self._serial = None

    def _require_open(self) -> Any:
        if self._serial is None:
            raise LogError(f"{self.port} is not open")
        return self._serial


# --- Telnet ------------------------------------------------------------------------------------

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240


class TelnetParser:
    """Separates Telnet (RFC 854) commands from data.

    Every option the server proposes is refused, which leaves a plain line-mode connection:
    enough for a log stream or a simple shell. State carries over between chunks, so a command
    split across two reads is still recognized.
    """

    def __init__(self) -> None:
        self._state = "data"  # data, iac, option, sub, sub_iac
        self._verb = 0

    def feed(self, chunk: bytes) -> tuple[bytes, bytes]:
        """Return (data for the reader, replies to send back to the server)."""
        data = bytearray()
        replies = bytearray()
        for byte in chunk:
            if self._state == "data":
                if byte == IAC:
                    self._state = "iac"
                else:
                    data.append(byte)
            elif self._state == "iac":
                self._command(byte, data)
            elif self._state == "option":
                replies += self._refuse(byte)
                self._state = "data"
            elif self._state == "sub":  # skip subnegotiation until IAC SE
                self._state = "sub_iac" if byte == IAC else "sub"
            else:
                self._state = "data" if byte == SE else "sub"
        return bytes(data), bytes(replies)

    def _command(self, byte: int, data: bytearray) -> None:
        if byte == IAC:
            data.append(IAC)  # an escaped 255 data byte
            self._state = "data"
        elif byte in (DO, DONT, WILL, WONT):
            self._verb = byte
            self._state = "option"
        elif byte == SB:
            self._state = "sub"
        else:  # NOP, GA, and other two-byte commands carry no data
            self._state = "data"

    def _refuse(self, option: int) -> bytes:
        if self._verb == DO:
            return bytes((IAC, WONT, option))
        if self._verb == WILL:
            return bytes((IAC, DONT, option))
        return b""  # DONT and WONT need no answer when the option is already off


class TelnetTransport:
    """A Telnet console, such as a shell on a development board.

    Roku developer builds also expose debug consoles over plain TCP on ports 8085 and up; those
    work here too, since a connection without Telnet commands is just a byte stream.
    """

    newline = b"\r\n"  # the Telnet end of line

    def __init__(self, host: str, port: int = 23) -> None:
        self.host = host
        self.port = port
        self._socket: socket.socket | None = None
        self._parser = TelnetParser()

    @property
    def label(self) -> str:
        return f"telnet {self.host}:{self.port}"

    def open(self) -> None:
        try:
            self._socket = socket.create_connection((self.host, self.port), CONNECT_TIMEOUT)
        except OSError as e:
            raise LogError(f"cannot connect to {self.host}:{self.port}: {e}") from e
        self._parser = TelnetParser()

    def read(self, timeout: float) -> bytes:
        sock = self._require_open()
        sock.settimeout(timeout)
        try:
            chunk = sock.recv(4096)
        except TimeoutError:
            return b""
        except OSError as e:
            raise LogError(f"{self.host}:{self.port}: {e}") from e
        if not chunk:
            raise LogError(f"{self.host}:{self.port} closed the connection")
        data, replies = self._parser.feed(chunk)
        if replies:
            self._send(replies)
        return data

    def write(self, data: bytes) -> None:
        self._send(data.replace(bytes((IAC,)), bytes((IAC, IAC))))

    def close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def _send(self, data: bytes) -> None:
        try:
            self._require_open().sendall(data)
        except OSError as e:
            raise LogError(f"{self.host}:{self.port}: {e}") from e

    def _require_open(self) -> socket.socket:
        if self._socket is None:
            raise LogError(f"{self.host}:{self.port} is not connected")
        return self._socket


# --- SSH ---------------------------------------------------------------------------------------


class SSHTransport:
    """An SSH shell, or one command's output (e.g. ``logcat`` or ``dmesg -w``), through paramiko
    (optional extra: ``pip install 'tvpilot[ssh]'``).

    Logs in with ``password`` if given, else with ``key_file`` or the usual keys and agent.
    Host keys are checked against ``~/.ssh/known_hosts`` unless ``accept_unknown_host`` is set.
    """

    newline = b"\n"

    def __init__(
        self,
        host: str,
        port: int = 22,
        *,
        user: str | None = None,
        password: str | None = None,
        key_file: str | None = None,
        command: str | None = None,
        accept_unknown_host: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.key_file = key_file
        self.command = command
        self.accept_unknown_host = accept_unknown_host
        self._client: Any = None
        self._channel: Any = None

    @property
    def label(self) -> str:
        where = f"{self.user}@{self.host}" if self.user else self.host
        if self.port != 22:  # noqa: PLR2004 - the SSH port
            where += f":{self.port}"
        return f"ssh {where}" + (f" ({self.command})" if self.command else "")

    def open(self) -> None:
        try:
            import paramiko  # noqa: PLC0415 - optional dependency
        except ImportError as e:
            raise LogError("SSH needs paramiko: pip install 'tvpilot[ssh]'") from e
        client = paramiko.SSHClient()
        client.load_system_host_keys()
        client.set_missing_host_key_policy(
            paramiko.AutoAddPolicy() if self.accept_unknown_host else paramiko.RejectPolicy()
        )
        try:
            client.connect(
                self.host,
                port=self.port,
                username=self.user,
                password=self.password,
                key_filename=self.key_file,
                timeout=CONNECT_TIMEOUT,
                look_for_keys=self.password is None,
                allow_agent=self.password is None,
            )
            transport = client.get_transport()
            if transport is None:  # pragma: no cover - connect() succeeded
                raise LogError(f"{self.label}: no connection")
            channel = transport.open_session()
            channel.get_pty(width=200)
            if self.command:
                channel.exec_command(self.command)
            else:
                channel.invoke_shell()
        except paramiko.BadHostKeyException as e:
            client.close()
            raise LogError(f"{self.host}: the host key has changed: {e}") from e
        except paramiko.SSHException as e:
            client.close()
            hint = ""
            if "not found in known_hosts" in str(e):
                hint = " (add it with ssh-keyscan, or accept unknown host keys)"
            raise LogError(f"{self.label}: {e}{hint}") from e
        except OSError as e:
            client.close()
            raise LogError(f"cannot connect to {self.host}:{self.port}: {e}") from e
        self._client, self._channel = client, channel

    def read(self, timeout: float) -> bytes:
        channel = self._require_open()
        channel.settimeout(timeout)
        try:
            chunk: bytes = channel.recv(4096)
        except TimeoutError:
            return b""
        except OSError as e:
            raise LogError(f"{self.label}: {e}") from e
        if not chunk:
            status = channel.exit_status_ready() and channel.recv_exit_status()
            ended = f"exited with status {status}" if status else "closed the connection"
            raise LogError(f"{self.label} {ended}")
        return chunk

    def write(self, data: bytes) -> None:
        try:
            self._require_open().sendall(data)
        except OSError as e:
            raise LogError(f"{self.label}: {e}") from e

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = self._channel = None

    def _require_open(self) -> Any:
        if self._channel is None:
            raise LogError(f"{self.label} is not connected")
        return self._channel
