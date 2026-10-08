import queue
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole
from tvpilot.logs import (
    LineKind,
    LogError,
    LogLine,
    LogSession,
    SerialTransport,
    SessionStatus,
    SSHTransport,
    TelnetTransport,
    list_serial_ports,
    parse_source,
)
from tvpilot.logs import session as session_module
from tvpilot.logs.session import clean
from tvpilot.logs.transports import DO, DONT, IAC, SB, SE, WILL, WONT, TelnetParser


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.01)


class FakeTransport:
    label = "fake console"
    newline = b"\n"

    def __init__(self, *chunks: bytes | Exception, failed_opens: int = 0) -> None:
        self.chunks: queue.Queue[bytes | Exception] = queue.Queue()
        for chunk in chunks:
            self.chunks.put(chunk)
        self.failed_opens = failed_opens
        self.opens = 0
        self.written: list[bytes] = []

    def open(self) -> None:
        self.opens += 1
        if self.opens <= self.failed_opens:
            raise LogError("connection refused")

    def read(self, timeout: float) -> bytes:
        try:
            chunk = self.chunks.get(timeout=timeout)
        except queue.Empty:
            return b""
        if isinstance(chunk, Exception):
            raise chunk
        return chunk

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def close(self) -> None:
        pass


def texts(session: LogSession, kind: LineKind = LineKind.RX) -> list[str]:
    return [line.text for line in session.lines_since(0) if line.kind is kind]


# --- lines -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("plain\r", "plain"),
        ("\x1b[1;31mred\x1b[0m text", "red text"),
        ("10%\r50%\r100%", "100%"),
        ("bell\x07 and\x00 nul", "bell and nul"),
        ("\x1b]0;title\x07prompt", "prompt"),
        ("tab\tkept", "tab\tkept"),
    ],
)
def test_clean(raw: str, expected: str) -> None:
    assert clean(raw) == expected


def test_line_format() -> None:
    line = LogLine(1, 0.0, "boot", LineKind.TX, "uart")
    assert line.format(timestamps=False) == "> boot"
    assert line.format(timestamps=False, source=True) == "[uart] > boot"
    assert line.format().startswith("[")
    assert line.to_dict() == {"id": 1, "time": 0.0, "text": "boot", "kind": "tx"}


# --- sessions ----------------------------------------------------------------------------------


def test_session_splits_lines_across_chunks() -> None:
    transport = FakeTransport(b"first li", b"ne\r\nsecond\nthi", b"rd\n")
    with LogSession(transport, name="dut") as session:
        assert session.wait_connected(5)
        wait_for(lambda: len(texts(session)) == 3)
        assert texts(session) == ["first line", "second", "third"]
        info = texts(session, LineKind.INFO)
        assert info == ["connected to fake console"]
        assert all(line.source == "dut" for line in session.lines_since(0))
    assert session.status is SessionStatus.CLOSED


def test_utf8_split_inside_a_character() -> None:
    encoded = "café\n".encode()
    transport = FakeTransport(encoded[:4], encoded[4:])
    with LogSession(transport) as session:
        wait_for(lambda: texts(session) == ["café"])


def test_partial_line_is_shown_after_a_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "PARTIAL_LINE_DELAY", 0.05)
    transport = FakeTransport(b"login: ")
    with LogSession(transport) as session:
        wait_for(lambda: texts(session) == ["login: "])


def test_send_and_history() -> None:
    transport = FakeTransport()
    with LogSession(transport) as session:
        session.wait_connected(5)
        session.send("dmesg")
        assert transport.written == [b"dmesg\n"]
        assert texts(session, LineKind.TX) == ["dmesg"]


def test_send_when_not_connected() -> None:
    session = LogSession(FakeTransport())
    with pytest.raises(LogError, match="not connected"):
        session.send("ls")


def test_reconnects_after_errors() -> None:
    transport = FakeTransport(b"one\n", LogError("cable unplugged"), failed_opens=1)
    with LogSession(transport, retry_delay=0.01) as session:
        wait_for(lambda: transport.opens >= 3 and session.status is SessionStatus.CONNECTED)
        info = texts(session, LineKind.INFO)
        assert info[0] == "cannot connect: connection refused"
        assert "disconnected: cable unplugged" in info
        assert texts(session) == ["one"]


def test_without_reconnect_the_session_closes() -> None:
    session = LogSession(FakeTransport(failed_opens=1), reconnect=False).start()
    assert not session.wait_connected(5)
    wait_for(lambda: session.status is SessionStatus.CLOSED)
    assert session.error == "connection refused"
    session.close()


def test_old_lines_are_dropped_and_cursors_keep_working(tmp_path: Path) -> None:
    lines = b"".join(f"line {n}\n".encode() for n in range(30))
    log_file = tmp_path / "logs" / "dut.log"
    with LogSession(FakeTransport(lines), max_lines=10, log_file=log_file) as session:
        wait_for(lambda: session.next_id == 31)  # 1 info line + 30 lines
        assert session.first_id > 0
        kept = session.lines_since(0)
        assert len(kept) <= 10
        assert kept[-1].text == "line 29"
        assert session.lines_since(session.next_id) == []
        assert "line 29" in session.text()
        session.clear()
        assert session.lines_since(0) == []
        assert session.next_id == 31
    written = log_file.read_text().splitlines()
    assert len(written) == 31
    assert written[-1].endswith("] line 29")


def test_lines_since_waits_for_new_lines() -> None:
    transport = FakeTransport()
    with LogSession(transport) as session:
        session.wait_connected(5)
        cursor = session.next_id
        threading.Timer(0.05, transport.chunks.put, [b"late\n"]).start()
        lines = session.lines_since(cursor, timeout=5)
        assert [line.text for line in lines] == ["late"]


# --- sources -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "port", "baud"),
    [
        ("/dev/ttyUSB0", "/dev/ttyUSB0", 115200),
        ("COM3", "COM3", 115200),
        ("serial:/dev/ttyACM1?baud=921600", "/dev/ttyACM1", 921600),
        ("serial:///dev/ttyS0", "/dev/ttyS0", 115200),
        ("serial://COM7?baud=57600", "COM7", 57600),
        ("serial:loop://", "loop://", 115200),
    ],
)
def test_parse_serial(text: str, port: str, baud: int) -> None:
    transport = parse_source(text)
    assert isinstance(transport, SerialTransport)
    assert (transport.port, transport.baud) == (port, baud)


def test_parse_telnet() -> None:
    transport = parse_source("telnet://192.168.1.20:8085")
    assert isinstance(transport, TelnetTransport)
    assert transport.label == "telnet 192.168.1.20:8085"
    default = parse_source("telnet://tv.local")
    assert isinstance(default, TelnetTransport)
    assert default.port == 23


def test_parse_ssh() -> None:
    transport = parse_source(
        "ssh://root@10.0.0.5:2222?cmd=logcat%20-v%20time&key=~/.ssh/dut&hostkey=accept",
        env={"TVPILOT_SSH_PASSWORD": "from-env"},
    )
    assert isinstance(transport, SSHTransport)
    assert (transport.host, transport.port, transport.user) == ("10.0.0.5", 2222, "root")
    assert transport.command == "logcat -v time"
    assert transport.key_file == "~/.ssh/dut"
    assert transport.accept_unknown_host
    assert transport.password == "from-env"
    assert transport.label == "ssh root@10.0.0.5:2222 (logcat -v time)"


def test_ssh_password_precedence() -> None:
    env = {"TVPILOT_SSH_PASSWORD": "env"}
    given = parse_source("ssh://u:url@h", password="given", env=env)
    in_url = parse_source("ssh://u:url@h", env=env)
    plain = parse_source("ssh://h", env={})
    assert isinstance(given, SSHTransport)
    assert isinstance(in_url, SSHTransport)
    assert isinstance(plain, SSHTransport)
    assert (given.password, in_url.password, plain.password) == ("given", "url", None)
    assert "url" not in in_url.label
    assert plain.label == "ssh h"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("http://x", "unknown log source"),
        ("serial:", "needs a port"),
        ("serial:COM1?speed=9600", "unknown serial option"),
        ("serial:COM1?baud=fast", "invalid baud"),
        ("telnet://", "needs a host"),
        ("telnet://host:99999", "invalid port"),
        ("ssh://", "needs a host"),
        ("ssh://h?command=ls", "unknown SSH option"),
    ],
)
def test_parse_errors(text: str, message: str) -> None:
    with pytest.raises(LogError, match=message):
        parse_source(text)


def test_list_serial_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    from serial.tools import list_ports  # noqa: PLC0415

    found = [
        SimpleNamespace(device="/dev/ttyUSB1", description="n/a"),
        SimpleNamespace(device="/dev/ttyUSB0", description="CP2102 USB to UART"),
    ]
    monkeypatch.setattr(list_ports, "comports", lambda: found)
    ports = list_serial_ports()
    assert [(p.device, p.description) for p in ports] == [
        ("/dev/ttyUSB0", "CP2102 USB to UART"),
        ("/dev/ttyUSB1", ""),
    ]


# --- serial ------------------------------------------------------------------------------------


def test_serial_loopback() -> None:
    transport = SerialTransport("loop://", 115200)
    assert transport.label == "serial loop:// @ 115200"
    with LogSession(transport) as session:
        assert session.wait_connected(5)
        session.send("echo hi")
        wait_for(lambda: texts(session) == ["echo hi"])  # loop:// echoes what is written


def test_serial_errors() -> None:
    transport = SerialTransport("/dev/tvpilot-no-such-port")
    with pytest.raises(LogError, match="cannot open"):
        transport.open()
    with pytest.raises(LogError, match="not open"):
        transport.read(0.1)
    with pytest.raises(LogError, match="not open"):
        transport.write(b"x")


def test_serial_without_pyserial(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in ("serial", "serial.tools", "serial.tools.list_ports"):
        monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(LogError, match=r"tvpilot\[serial\]"):
        SerialTransport("COM1").open()
    assert list_serial_ports() == []


# --- telnet ------------------------------------------------------------------------------------


def test_telnet_parser_refuses_options_and_keeps_data() -> None:
    parser = TelnetParser()
    stream = bytes([IAC, DO, 24, IAC, WILL, 1, IAC, DONT, 3]) + b"hi" + bytes([IAC, IAC])
    stream += bytes([IAC, SB, 24, 1, IAC, IAC, IAC, SE, IAC, 241]) + b"!"
    data, replies = parser.feed(stream)
    assert data == b"hi\xff!"
    assert replies == bytes([IAC, WONT, 24, IAC, DONT, 1])


def test_telnet_parser_keeps_state_between_chunks() -> None:
    parser = TelnetParser()
    first = parser.feed(b"a" + bytes([IAC]))
    second = parser.feed(bytes([DO]))
    third = parser.feed(bytes([31]) + b"b")
    assert (first, second, third) == ((b"a", b""), (b"", b""), (b"b", bytes([IAC, WONT, 31])))


@pytest.fixture
def telnet_server() -> Iterator[tuple[int, "queue.Queue[bytes]", list[socket.socket]]]:
    """A one-connection server that greets with a negotiation and two lines."""
    server = socket.create_server(("127.0.0.1", 0))
    received: queue.Queue[bytes] = queue.Queue()
    clients: list[socket.socket] = []

    def serve() -> None:
        conn, _ = server.accept()
        clients.append(conn)
        conn.sendall(bytes([IAC, DO, 24]) + b"BusyBox v1.36\r\n# ready\r\n")
        while chunk := conn.recv(1024):
            received.put(chunk)

    threading.Thread(target=serve, daemon=True).start()
    yield server.getsockname()[1], received, clients
    for conn in clients:
        conn.close()
    server.close()


def test_telnet_session(telnet_server: tuple[int, "queue.Queue[bytes]", list[Any]]) -> None:
    port, received, clients = telnet_server
    with LogSession(TelnetTransport("127.0.0.1", port), reconnect=False) as session:
        wait_for(lambda: texts(session) == ["BusyBox v1.36", "# ready"])
        assert received.get(timeout=5) == bytes([IAC, WONT, 24])
        session.send("cat /proc/\xff")
        assert received.get(timeout=5) == "cat /proc/\xff".encode() + b"\r\n"
        clients[0].shutdown(socket.SHUT_RDWR)
        wait_for(lambda: session.status is SessionStatus.CLOSED)
        assert "closed the connection" in session.error


def test_telnet_connect_failure() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    transport = TelnetTransport("127.0.0.1", port)
    with pytest.raises(LogError, match="cannot connect"):
        transport.open()
    with pytest.raises(LogError, match="not connected"):
        transport.read(0.1)


# --- ssh ---------------------------------------------------------------------------------------


class FakeChannel:
    def __init__(self, chunks: list[bytes], status: int = 0) -> None:
        self.chunks = list(chunks)
        self.status = status
        self.sent: list[bytes] = []
        self.started: tuple[str, ...] = ()

    def get_pty(self, width: int) -> None:
        pass

    def exec_command(self, command: str) -> None:
        self.started = ("exec", command)

    def invoke_shell(self) -> None:
        self.started = ("shell",)

    def settimeout(self, timeout: float) -> None:
        pass

    def recv(self, size: int) -> bytes:
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        if chunk == b"<timeout>":
            raise TimeoutError
        return chunk

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def exit_status_ready(self) -> bool:
        return True

    def recv_exit_status(self) -> int:
        return self.status


def fake_paramiko(channel: FakeChannel) -> SimpleNamespace:
    """A stand-in for paramiko; set ``errors`` to make ``connect`` raise."""

    class SSHException(Exception):
        pass

    class BadHostKeyException(SSHException):
        pass

    calls: dict[str, Any] = {}
    errors: list[Exception] = []

    class SSHClient:
        def load_system_host_keys(self) -> None:
            pass

        def set_missing_host_key_policy(self, policy: str) -> None:
            calls["policy"] = policy

        def connect(self, host: str, **options: Any) -> None:
            calls.update(host=host, **options)
            if errors:
                raise errors[0]

        def get_transport(self) -> SimpleNamespace:
            return SimpleNamespace(open_session=lambda: channel)

        def close(self) -> None:
            calls["closed"] = True

    return SimpleNamespace(
        SSHClient=SSHClient,
        AutoAddPolicy=lambda: "auto",
        RejectPolicy=lambda: "reject",
        SSHException=SSHException,
        BadHostKeyException=BadHostKeyException,
        calls=calls,
        errors=errors,
    )


def test_ssh_command(monkeypatch: pytest.MonkeyPatch) -> None:
    channel = FakeChannel([b"<timeout>", b"log line\n"], status=1)
    paramiko = fake_paramiko(channel)
    monkeypatch.setitem(sys.modules, "paramiko", paramiko)
    transport = SSHTransport("dut", user="root", password="pw", command="logcat")
    transport.open()
    assert channel.started == ("exec", "logcat")
    assert paramiko.calls["policy"] == "reject"
    assert paramiko.calls["password"] == "pw"
    assert paramiko.calls["look_for_keys"] is False
    assert transport.read(0.1) == b""
    assert transport.read(0.1) == b"log line\n"
    transport.write(b"q")
    assert channel.sent == [b"q"]
    with pytest.raises(LogError, match="exited with status 1"):
        transport.read(0.1)
    transport.close()
    assert paramiko.calls["closed"]
    with pytest.raises(LogError, match="not connected"):
        transport.write(b"x")


def test_ssh_shell_with_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    channel = FakeChannel([])
    paramiko = fake_paramiko(channel)
    monkeypatch.setitem(sys.modules, "paramiko", paramiko)
    transport = SSHTransport("dut", accept_unknown_host=True)
    transport.open()
    assert channel.started == ("shell",)
    assert paramiko.calls["policy"] == "auto"
    assert paramiko.calls["look_for_keys"] is True
    with pytest.raises(LogError, match="closed the connection"):
        transport.read(0.1)


@pytest.mark.parametrize(
    ("error_name", "message"),
    [
        ("unknown_host", "add it with ssh-keyscan"),
        ("bad_key", "host key has changed"),
        ("refused", "cannot connect"),
    ],
)
def test_ssh_connect_errors(monkeypatch: pytest.MonkeyPatch, error_name: str, message: str) -> None:
    paramiko = fake_paramiko(FakeChannel([]))
    error = {
        "unknown_host": paramiko.SSHException("Server 'dut' not found in known_hosts"),
        "bad_key": paramiko.BadHostKeyException("mismatch"),
        "refused": ConnectionRefusedError("refused"),
    }[error_name]
    paramiko.errors.append(error)
    monkeypatch.setitem(sys.modules, "paramiko", paramiko)
    with pytest.raises(LogError, match=message):
        SSHTransport("dut").open()
    assert paramiko.calls["closed"]


def test_ssh_without_paramiko(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "paramiko", None)
    with pytest.raises(LogError, match=r"tvpilot\[ssh\]"):
        SSHTransport("dut").open()


# --- simulator console -------------------------------------------------------------------------


def test_simulator_console_reports_what_the_tv_does() -> None:
    tv = SimulatedTV()
    with LogSession(SimulatorConsole(tv)) as session:
        session.wait_connected(5)
        for key in ("Right", "Select", "Play", "Back"):
            tv.press(key)
        tv.press("PowerOff")
        tv.press("PowerOn")
        for command in ("help", "state", "apps", "keys", "crash", "nope --x"):
            session.send(command)
        session.send("")
        wait_for(lambda: any("not found" in text for text in texts(session)))
    output = "\n".join(texts(session))
    for expected in (
        "input: key Right",
        "app: launching TubeView (id 1002)",
        "player: TubeView playing",
        "app: TubeView exited",
        "power: standby",
        "power: on",
        "commands: help",
        "Home screen.",
        "1003  MusicBox",
        "last keys: Right Select Play Back PowerOff PowerOn",
        "Kernel panic",
        "sh: nope: not found",
    ):
        assert expected in output
    assert texts(session)[0].startswith("[    0.")
    tv.press("Home")  # the console is detached once closed


def test_simulator_console_settings_and_closed_errors() -> None:
    tv = SimulatedTV()
    console = SimulatorConsole(tv)
    with pytest.raises(LogError):
        console.read(0.01)
    with pytest.raises(LogError):
        console.write(b"help\n")
    console.open()
    for key in ("Down", "Right", "Select", "Down", "Select", "Select", "Down", "Select"):
        tv.press(key)  # Settings > Display > Picture mode > Vivid
    output = console.read(0.1).decode()
    assert "settings: Picture mode = Vivid" in output
    console.close()
