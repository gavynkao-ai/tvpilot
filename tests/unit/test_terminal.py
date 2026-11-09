"""The terminal view: drawing console lines, the partial line, and keys typed into a console."""

import json
import queue
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from tvpilot.devices import RokuDevice
from tvpilot.logs import LineKind, LogError, LogSession
from tvpilot.logs import session as session_module
from tvpilot.logs.terminal import Rendered, render_line
from tvpilot.web import WebState, create_app


class FakeTransport:
    label = "fake console"
    newline = b"\n"

    def __init__(self, *chunks: bytes) -> None:
        self.chunks: queue.Queue[bytes] = queue.Queue()
        for chunk in chunks:
            self.chunks.put(chunk)
        self.written: list[bytes] = []

    def open(self) -> None:
        pass

    def read(self, timeout: float) -> bytes:
        try:
            return self.chunks.get(timeout=timeout)
        except queue.Empty:
            return b""

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def close(self) -> None:
        pass


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.01)


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        ("plain", "plain"),
        ("abc\rX", "Xbc"),  # a carriage return goes back and overwrites
        ("10%\r50%\r100%", "100%"),
        ("# ls\b \bx", "# lx"),  # a shell erasing a character echoes "\b \b"
        ("a\tb", "a       b"),
        ("ab\tc", "ab      c"),
        ("pro\x1b[2Dxy", "pxy"),  # cursor left
        ("a\x1b[3Cb", "a   b"),  # cursor right, past the end
        ("abcdef\x1b[3G!", "ab!def"),  # to column 3
        ("abc\x1b[2D\x1b[K", "a"),  # erase to the end
        ("abc\x1b[1D\x1b[1K", "   "),  # erase to the start
        ("x\x1b[2Ky", " y"),  # erase the whole line; the cursor stays
        ("\x1b]0;title\x07prompt", "prompt"),
        ("bell\x07 and\x00 nul\x7f", "bell and nul"),
        ("login: ", "login: "),  # trailing spaces of a prompt stay
        ("\x1b[?25lhidden cursor\x1b[?25h", "hidden cursor"),
    ],
)
def test_render_line_text(raw: str, text: str) -> None:
    assert render_line(raw).text == text


def test_render_line_colors() -> None:
    assert render_line("\x1b[1;31mERROR\x1b[0m: boom") == Rendered(
        "ERROR: boom", (("ERROR", "1 31"), (": boom", ""))
    )
    assert render_line("plain") == Rendered("plain")
    assert render_line("\x1b[32mgreen\x1b[39m \x1b[44mon blue\x1b[49m").spans == (
        ("green", "32"),
        (" ", ""),
        ("on blue", "44"),
    )
    assert render_line("\x1b[38;5;208mo\x1b[48;2;1;2;3mx\x1b[m").spans == (
        ("o", "38;5;208"),
        ("x", "38;5;208 48;2;1;2;3"),
    )
    assert render_line("\x1b[1;4mbu\x1b[22mu\x1b[24m.").spans == (
        ("bu", "1 4"),
        ("u", "4"),
        (".", ""),
    )
    assert render_line("\x1b[7minv\x1b[27m\x1b[3mi\x1b[23m\x1b[2md\x1b[22m").spans == (
        ("inv", "7"),
        ("i", "3"),
        ("d", "2"),
    )
    # An overwritten character takes the style it was overwritten with.
    assert render_line("\x1b[31mab\x1b[0m\rX").spans == (("X", ""), ("b", "31"))
    assert render_line("\x1b[95m\x1b[105mx").spans == (("x", "95 105"),)


def test_lines_keep_their_colors() -> None:
    transport = FakeTransport(b"\x1b[31mred\x1b[0m line\r\n")
    with LogSession(transport) as session:
        wait_for(lambda: any(line.text == "red line" for line in session.lines_since(0)))
        [line] = [line for line in session.lines_since(0) if line.kind is LineKind.RX]
    assert line.spans == (("red", "31"), (" line", ""))
    assert line.to_dict()["spans"] == [["red", "31"], [" line", ""]]
    assert "open" not in line.to_dict()


def test_follow_shows_the_partial_line_as_it_changes() -> None:
    transport = FakeTransport(b"# ", b"l", b"s")
    with LogSession(transport) as session:
        session.wait_connected(5)
        seen: list[str] = []
        revision, cursor = -1, 0
        deadline = time.monotonic() + 5
        while "# ls" not in seen and time.monotonic() < deadline:
            lines, partial, revision = session.follow(cursor, revision, timeout=1)
            cursor += len(lines)
            seen.append(partial.text)
        assert "# ls" in seen
        transport.chunks.put(b"\r\nfile.txt\n")
        wait_for(lambda: [ln.text for ln in session.lines_since(0)][-2:] == ["# ls", "file.txt"])
        assert session.follow(session.next_id, revision)[1].text == ""


def test_a_quiet_prompt_becomes_an_open_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "PARTIAL_LINE_DELAY", 0.05)
    transport = FakeTransport(b"login: ")
    with LogSession(transport) as session:
        wait_for(lambda: any(line.text == "login: " for line in session.lines_since(0)))
        line = session.lines_since(0)[-1]
        assert line.open
        assert line.to_dict()["open"] is True


def test_no_open_line_while_typing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "PARTIAL_LINE_DELAY", 0.05)
    monkeypatch.setattr(session_module, "TYPING_PAUSE", 0.4)
    transport = FakeTransport()
    with LogSession(transport) as session:
        session.wait_connected(5)
        session.write(b"l")
        transport.chunks.put(b"# l")  # the echo
        time.sleep(0.25)  # longer than PARTIAL_LINE_DELAY, shorter than TYPING_PAUSE
        assert not any(line.text == "# l" for line in session.lines_since(0))
        assert session.follow(0, -1)[1].text == "# l"
        wait_for(lambda: any(line.text == "# l" for line in session.lines_since(0)))


def test_write_sends_keys_as_typed() -> None:
    transport = FakeTransport()
    with LogSession(transport) as session:
        session.wait_connected(5)
        session.write(b"\x03")
        session.write("é".encode())
        assert transport.written == [b"\x03", "é".encode()]
        assert not [line for line in session.lines_since(0) if line.kind is LineKind.TX]
    with pytest.raises(LogError, match="not connected"):
        session.write(b"x")


def test_newline_setting() -> None:
    transport = FakeTransport()
    with LogSession(transport) as session:
        session.wait_connected(5)
        assert session.newline_name == "lf"  # the transport's own
        session.set_newline("crlf")
        session.send("help")
        assert transport.written == [b"help\r\n"]
        assert session.newline_name == "crlf"
        with pytest.raises(LogError, match="unknown newline"):
            session.set_newline("nl")


def test_web_terminal(tmp_path: Path, roku: RokuDevice) -> None:
    transport = FakeTransport(b"\x1b[32m#\x1b[0m ")
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
    )
    with LogSession(transport) as session:
        session.wait_connected(5)
        session_id = state.logs.adopt(session)
        client = TestClient(create_app(state))
        wait_for(lambda: session.follow(0, -1)[1].text == "# ")

        response = client.post(f"/api/logs/{session_id}/write", json={"data": "ls\t\u0003"})
        assert response.json() == {"ok": True}
        assert transport.written == [b"ls\t\x03"]
        assert client.post(f"/api/logs/{session_id}/write", json={"data": ""}).status_code == 422

        info = client.patch(f"/api/logs/{session_id}", json={"newline": "cr"}).json()
        assert info["newline"] == "cr"
        assert client.patch(f"/api/logs/{session_id}", json={"newline": "x"}).status_code == 422
        client.post(f"/api/logs/{session_id}/send", json={"text": "ok"})
        assert transport.written[-1] == b"ok\r"

        text = client.get(f"/api/logs/{session_id}/stream?since=0&follow=false").text
        [message] = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data:")]
        assert message["partial"] == {"text": "# ", "spans": [["#", "32"], [" ", ""]]}
        session.close()
    response = client.post(f"/api/logs/{session_id}/write", json={"data": "x"})
    assert response.status_code == 409


def test_web_terminal_socket(tmp_path: Path, roku: RokuDevice) -> None:
    transport = FakeTransport()
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
    )
    with LogSession(transport) as session:
        session.wait_connected(5)
        session_id = state.logs.adopt(session)
        client = TestClient(create_app(state))
        url = f"/api/logs/{session_id}/terminal"
        with client.websocket_connect(url) as socket:
            socket.send_text("l")
            socket.send_text("s\r")
            socket.send_text("")  # ignored
            wait_for(lambda: transport.written == [b"l", b"s\r"])

        # Another web page must not type into the console: browsers send its Origin.
        evil = {"origin": "https://evil.example"}
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            client.websocket_connect(url, headers=evil) as s,
        ):
            s.receive_text()
        assert refused.value.code == 1008
        own = {"origin": "http://testserver"}
        with client.websocket_connect(url, headers=own) as socket:
            socket.send_text("ok")
            wait_for(lambda: transport.written[-1] == b"ok")
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/api/logs/99/terminal") as s,
        ):
            s.receive_text()

        session.close()
        with client.websocket_connect(url) as socket:
            socket.send_text("x")
            assert "not connected" in socket.receive_json()["error"]


def test_web_terminal_socket_needs_the_token(tmp_path: Path, roku: RokuDevice) -> None:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        token="secret-token",
    )
    with LogSession(FakeTransport()) as session:
        session.wait_connected(5)
        session_id = state.logs.adopt(session)
        client = TestClient(create_app(state))
        url = f"/api/logs/{session_id}/terminal"
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(url) as s:
            s.receive_text()
        with client.websocket_connect(url + "?token=secret-token") as socket:
            socket.send_text("a")
        client.cookies.set("tvpilot_token", "secret-token")
        with client.websocket_connect(url) as socket:
            socket.send_text("b")
