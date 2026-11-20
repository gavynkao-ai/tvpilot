"""UART controls: framing and flow control, live changes, a break, and the DTR/RTS lines."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tvpilot.devices import RokuDevice
from tvpilot.logs import LogError, LogSession, SerialSettings, SerialTransport, parse_source
from tvpilot.web import WebState, create_app


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.01)


def test_settings() -> None:
    default = SerialSettings()
    assert (default.frame, default.flow) == ("8N1", "none")
    assert SerialSettings(bits=7, parity="E", stop=1.5).frame == "7E1.5"
    assert SerialSettings(921600, 8, "O", 2.0, "rtscts").pyserial() == {
        "baudrate": 921600,
        "bytesize": 8,
        "parity": "O",
        "stopbits": 2,
        "rtscts": True,
        "xonxoff": False,
        "dsrdtr": False,
    }
    assert SerialSettings(stop=1.5).pyserial()["stopbits"] == 1.5


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"baud": 0}, "baud"),
        ({"bits": 9}, "data bits"),
        ({"parity": "X"}, "parity"),
        ({"stop": 3.0}, "stop bits"),
        ({"flow": "cts"}, "flow control"),
    ],
)
def test_settings_are_checked(changes: dict[str, object], problem: str) -> None:
    with pytest.raises(LogError, match=problem):
        SerialSettings(**changes)  # type: ignore[arg-type]


def test_sources_with_serial_options() -> None:
    transport = parse_source("serial:COM7?baud=9600&bits=7&parity=e&stop=2&flow=XONXOFF")
    assert isinstance(transport, SerialTransport)
    assert transport.settings == SerialSettings(9600, 7, "E", 2.0, "xonxoff")
    assert transport.label == "serial COM7 @ 9600 7E2 xonxoff"
    assert parse_source("COM7").label == "serial COM7 @ 115200"
    for bad, problem in [
        ("serial:COM7?speed=9600", "unknown serial option 'speed'"),
        ("serial:COM7?bits=x", "invalid data or stop bits"),
        ("serial:COM7?parity=Q", "parity"),
    ]:
        with pytest.raises(LogError, match=problem):
            parse_source(bad)


@pytest.fixture
def loop() -> Iterator[SerialTransport]:
    transport = SerialTransport("loop://", settings=SerialSettings(bits=7, parity="E"))
    transport.open()
    yield transport
    transport.close()


def test_open_with_the_settings_and_change_them_live(loop: SerialTransport) -> None:
    port = loop._serial
    assert (port.baudrate, port.bytesize, port.parity) == (115200, 7, "E")
    loop.configure(SerialSettings(baud=921600, flow="rtscts"))
    assert (port.baudrate, port.bytesize, port.rtscts) == (921600, 8, True)
    assert loop.label == "serial loop:// @ 921600 rtscts"
    loop.write(b"still works\n")
    assert loop.read(1.0) == b"still works\n"


def test_configure_a_closed_port_applies_on_open() -> None:
    transport = SerialTransport("loop://")
    transport.configure(SerialSettings(baud=57600))
    transport.open()
    try:
        assert transport._serial.baudrate == 57600
    finally:
        transport.close()


def test_break_and_control_lines(loop: SerialTransport) -> None:
    loop.send_break(0.01)
    loop.set_lines(dtr=False)
    status = loop.lines()
    assert (status["dtr"], status["rts"]) == (False, True)
    assert set(status) == {"dtr", "rts", "cts", "dsr", "ri", "cd"}
    loop.set_lines(dtr=True, rts=False)
    assert (loop.lines()["dtr"], loop.lines()["rts"]) == (True, False)


def test_controls_need_an_open_port() -> None:
    closed = SerialTransport("loop://")
    for action in (closed.send_break, closed.lines, lambda: closed.set_lines(dtr=True)):
        with pytest.raises(LogError, match="not open"):
            action()


def test_web_serial_controls(tmp_path: Path, roku: RokuDevice) -> None:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
    )
    client = TestClient(create_app(state))
    with LogSession(SerialTransport("loop://")) as session:
        assert session.wait_connected(5)
        session_id = state.logs.adopt(session)
        info = client.get("/api/logs").json()["sessions"][0]
        assert info["serial"] is True

        serial = client.get(f"/api/logs/{session_id}/serial").json()
        assert serial["settings"] == {
            "baud": 115200,
            "bits": 8,
            "parity": "N",
            "stop": 1.0,
            "flow": "none",
        }
        assert serial["lines"]["dtr"] is True

        changed = client.put(
            f"/api/logs/{session_id}/serial", json={"baud": 921600, "bits": 7, "parity": "O"}
        ).json()
        assert changed["label"] == "serial loop:// @ 921600 7O1"
        assert session.name == "serial loop:// @ 921600 7O1"  # it was named after its settings
        bad = client.put(f"/api/logs/{session_id}/serial", json={"baud": 9600, "stop": 3})
        assert bad.status_code == 400
        assert client.put(f"/api/logs/{session_id}/serial", json={"baud": 0}).status_code == 422

        lines = client.post(f"/api/logs/{session_id}/lines", json={"dtr": False}).json()
        assert lines["lines"]["dtr"] is False
        assert client.post(f"/api/logs/{session_id}/break", json={"duration": 0.01}).json() == {
            "ok": True
        }
        session.close()
        assert client.get(f"/api/logs/{session_id}/serial").json()["lines"] is None
        assert client.post(f"/api/logs/{session_id}/break", json={}).status_code == 409


def test_web_serial_controls_are_for_serial_ports(tmp_path: Path, roku: RokuDevice) -> None:
    from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole  # noqa: PLC0415

    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
    )
    client = TestClient(create_app(state))
    with LogSession(SimulatorConsole(SimulatedTV())) as session:
        session_id = state.logs.adopt(session)
        response = client.get(f"/api/logs/{session_id}/serial")
        assert response.status_code == 400
        assert "not a serial port" in response.json()["detail"]
        assert client.get("/api/logs").json()["sessions"][0]["serial"] is False


def test_web_opening_a_port_twice_returns_the_open_session(
    tmp_path: Path, roku: RokuDevice
) -> None:
    """A serial port has one reader: a second "open" must not start a session that can never
    open it (Windows: access denied, retried forever)."""
    state = WebState(
        device=roku, device_label="sim", screen=None, specs_dir=tmp_path, model_factory=lambda: None
    )
    client = TestClient(create_app(state))
    with LogSession(SerialTransport("COM5")) as session:  # never started: no real port needed
        session_id = state.logs.adopt(session)
        again = client.post("/api/logs", json={"source": "com5"}).json()
        assert again["id"] == session_id
        assert len(client.get("/api/logs").json()["sessions"]) == 1
