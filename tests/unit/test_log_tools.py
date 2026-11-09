"""Log tools: saving a session to files, the raw bytes for a hex view, and ``logs --hex``."""

import base64
import queue
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.devices import RokuDevice
from tvpilot.logs import LogSession
from tvpilot.logs import session as session_module
from tvpilot.logs.terminal import hexdump
from tvpilot.web import WebState, create_app
from tvpilot.web.issues import Issues


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.01)


class FakeTransport:
    label = "fake console"
    newline = b"\n"

    def __init__(self, *chunks: bytes) -> None:
        self.chunks: queue.Queue[bytes] = queue.Queue()
        for chunk in chunks:
            self.chunks.put(chunk)

    def open(self) -> None:
        pass

    def read(self, timeout: float) -> bytes:
        try:
            return self.chunks.get(timeout=timeout)
        except queue.Empty:
            return b""

    def write(self, data: bytes) -> None:
        pass

    def close(self) -> None:
        pass


def test_hexdump() -> None:
    assert hexdump(b"hi\r\n\x1b[0m", 0x10) == [
        "00000010  68 69 0d 0a 1b 5b 30 6d                          |hi...[0m|"
    ]
    assert len(hexdump(bytes(40))) == 3
    assert hexdump(b"") == []


def test_saving_starts_stops_and_rotates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "MAX_FILE_BYTES", 60)
    transport = FakeTransport(b"before saving\n")
    path = tmp_path / "logs" / "uart.log"
    with LogSession(transport) as session:
        wait_for(lambda: any(line.text == "before saving" for line in session.lines_since(0)))
        assert session.saving_to is None
        session.start_file(path)
        assert session.saving_to == path
        for n in range(4):
            transport.chunks.put(f"line number {n}\n".encode())
        wait_for((tmp_path / "logs" / "uart-2.log").is_file)
        session.stop_file()
        assert session.saving_to is None
        transport.chunks.put(b"after saving\n")
        wait_for(lambda: any(line.text == "after saving" for line in session.lines_since(0)))
    saved = "".join(p.read_text(encoding="utf-8") for p in sorted(path.parent.iterdir()))
    assert "line number 0" in saved
    assert "line number 3" in saved
    assert "before saving" not in saved
    assert "after saving" not in saved
    assert path.read_text(encoding="utf-8").startswith("[")  # with times


def test_raw_bytes_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_module, "RAW_KEEP", 8)
    transport = FakeTransport(b"\x1b[31mab", b"cdefgh", b"ij\n")
    with LogSession(transport) as session:
        wait_for(lambda: session.raw()[1] + len(session.raw()[0]) == 16)
        data, offset = session.raw()
        assert data == b"cdefghij\n"  # the newest bytes, at least RAW_KEEP of them
        assert offset == 7
        assert session.raw(3) == (b"ij\n", 13)
        assert session.raw(0) == (b"", 16)


def test_web_file_and_raw(tmp_path: Path, roku: RokuDevice) -> None:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        issues=Issues(tmp_path / "data"),
    )
    client = TestClient(create_app(state))
    transport = FakeTransport(b"hello\r\n")
    with LogSession(transport, name="UART DUT1") as session:
        session_id = state.logs.adopt(session)
        wait_for(lambda: any(line.text == "hello" for line in session.lines_since(0)))

        info = client.post(f"/api/logs/{session_id}/file", json={"on": True}).json()
        saved = Path(info["file"])
        assert saved.parent == tmp_path / "data" / "logs"
        assert saved.name.startswith("uart-dut1-")
        again = client.post(f"/api/logs/{session_id}/file", json={"on": True}).json()
        assert again["file"] == info["file"]  # already saving: same file
        transport.chunks.put(b"kept\n")
        wait_for(lambda: "kept" in saved.read_text(encoding="utf-8"))
        stopped = client.post(f"/api/logs/{session_id}/file", json={"on": False}).json()
        assert stopped["file"] is None

        raw = client.get(f"/api/logs/{session_id}/raw").json()
        assert base64.b64decode(raw["data"]) == b"hello\r\nkept\n"
        assert raw["offset"] == 0
        tail = client.get(f"/api/logs/{session_id}/raw?limit=5").json()
        assert (base64.b64decode(tail["data"]), tail["offset"]) == (b"kept\n", 7)


def test_web_file_uses_the_log_dir(tmp_path: Path, roku: RokuDevice) -> None:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        log_dir=tmp_path / "chosen",
    )
    client = TestClient(create_app(state))
    with LogSession(FakeTransport()) as session:
        session_id = state.logs.adopt(session)
        info = client.post(f"/api/logs/{session_id}/file", json={"on": True}).json()
        assert Path(info["file"]).parent == tmp_path / "chosen"


def test_logs_hex(tmp_path: Path) -> None:
    args = ["logs", "serial:loop://", "--hex", "--run", "Hi", "--duration", "1"]
    store = cli._command_store(tmp_path)
    from tvpilot.logs.commands import checked  # noqa: PLC0415

    store.save(checked("Hi", "hi"))
    result = CliRunner().invoke(cli.app, [*args, "--data-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "00000000  68 69 0d" in result.output  # loop:// sends back "hi\r"
    assert "|hi.|" in result.output
