"""The Logs tab's API, ``tvpilot serve --log``, and ``tvpilot logs``."""

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.cli import app
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV
from tvpilot.logs import SerialPort
from tvpilot.web import WebState, create_app
from tvpilot.web import logs as web_logs

runner = CliRunner()


@pytest.fixture
def state(tmp_path: Path, tv: SimulatedTV, roku: RokuDevice) -> Iterator[WebState]:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        sleep=lambda _: None,
        simulator=tv,
        log_dir=tmp_path / "logs",
    )
    yield state
    state.logs.close_all()


@pytest.fixture
def client(state: WebState) -> TestClient:
    return TestClient(create_app(state))


def stream(client: TestClient, session_id: int, since: int = -1) -> list[dict[str, Any]]:
    response = client.get(f"/api/logs/{session_id}/stream?since={since}&follow=false")
    assert response.status_code == 200
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def stream_texts(client: TestClient, session_id: int) -> list[str]:
    return [line["text"] for message in stream(client, session_id) for line in message["lines"]]


def wait_for_text(client: TestClient, session_id: int, text: str) -> list[str]:
    deadline = time.monotonic() + 5
    while True:
        texts = stream_texts(client, session_id)
        if any(text in line for line in texts):
            return texts
        assert time.monotonic() < deadline, f"{text!r} never appeared in {texts}"
        time.sleep(0.02)


def test_simulator_console_session(client: TestClient, state: WebState, tmp_path: Path) -> None:
    assert client.get("/api/logs").json() == {"sessions": [], "simulator": True, "keywords": []}
    opened = client.post("/api/logs", json={"source": "sim", "name": "TV console"}).json()
    assert opened["status"] == "connected"
    assert opened["label"] == "simulator console"
    session_id = opened["id"]

    client.post("/api/press", json={"keys": ["Right"]})
    wait_for_text(client, session_id, "input: key Right")
    assert client.post(f"/api/logs/{session_id}/send", json={"text": "state"}).json()["ok"]
    texts = wait_for_text(client, session_id, "Home screen.")
    assert "state" in texts  # the command, shown as sent

    listed = client.get("/api/logs").json()["sessions"]
    assert [s["name"] for s in listed] == ["TV console"]
    assert listed[0]["lines"] >= 4

    download = client.get(f"/api/logs/{session_id}/download")
    assert 'filename="tv-console-' in download.headers["content-disposition"]
    assert "> state" in download.text
    saved = list((tmp_path / "logs").glob("tv-console-*.log"))
    assert len(saved) == 1
    assert "input: key Right" in saved[0].read_text()

    assert client.post(f"/api/logs/{session_id}/clear").json()["ok"]
    assert stream_texts(client, session_id) == []
    assert client.delete(f"/api/logs/{session_id}").json()["ok"]
    assert client.get("/api/logs").json()["sessions"] == []
    assert client.delete(f"/api/logs/{session_id}").status_code == 404
    assert client.get(f"/api/logs/{session_id}/stream").status_code == 404


def test_stream_resumes_from_last_event_id(client: TestClient) -> None:
    session_id = client.post("/api/logs", json={"source": "sim"}).json()["id"]
    first = stream(client, session_id)
    last_id = first[-1]["lines"][-1]["id"]
    client.post(f"/api/logs/{session_id}/send", json={"text": "help"})
    wait_for_text(client, session_id, "commands:")
    response = client.get(
        f"/api/logs/{session_id}/stream?follow=false", headers={"Last-Event-ID": str(last_id)}
    )
    resumed = [
        line["text"]
        for row in response.text.splitlines()
        if row.startswith("data: ")
        for line in json.loads(row.removeprefix("data: "))["lines"]
    ]
    assert resumed[0] == "help"


def test_stream_ends_when_the_session_closes(client: TestClient, state: WebState) -> None:
    session_id = client.post("/api/logs", json={"source": "sim"}).json()["id"]
    session = state.logs.get(session_id)
    threading.Timer(0.2, session.close).start()
    response = client.get(f"/api/logs/{session_id}/stream")  # follows until closed
    assert '"status": "closed"' in response.text


def test_open_errors(client: TestClient, state: WebState) -> None:
    bad = client.post("/api/logs", json={"source": "gopher://x"})
    assert bad.status_code == 400
    assert "unknown log source" in bad.json()["detail"]
    state.simulator = None
    assert client.post("/api/logs", json={"source": "sim"}).status_code == 400


def test_unreachable_source_reports_its_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows retries a refused connection for about 2 seconds before reporting it.
    monkeypatch.setattr(web_logs, "CONNECT_WAIT", 10)
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    opened = client.post("/api/logs", json={"source": f"telnet://127.0.0.1:{port}"}).json()
    assert opened["status"] in ("reconnecting", "connecting")
    assert "cannot connect" in opened["error"]
    sent = client.post(f"/api/logs/{opened['id']}/send", json={"text": "ls"})
    assert sent.status_code == 409


def test_serial_ports(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        web_logs, "list_serial_ports", lambda: [SerialPort("/dev/ttyUSB0", "CP2102")]
    )
    assert client.get("/api/logs/ports").json() == [
        {"device": "/dev/ttyUSB0", "description": "CP2102"}
    ]


def test_runs_record_open_sessions(client: TestClient, state: WebState) -> None:
    session_id = client.post("/api/logs", json={"source": "sim"}).json()["id"]
    spec = "name: Logged\nfail_on_log: [Kernel panic]\nsteps:\n  - press: Right\n"
    client.post("/api/run", json={"text": spec})
    job = state.jobs.wait()
    assert job is not None
    assert job.status == "passed"
    client.post(f"/api/logs/{session_id}/send", json={"text": "crash"})
    wait_for_text(client, session_id, "Kernel panic")
    client.delete(f"/api/logs/{session_id}")
    client.post("/api/run", json={"text": spec})
    job = state.jobs.wait()
    assert job is not None
    assert job.status == "failed"  # no log source open any more


def test_page_has_logs_tab(client: TestClient) -> None:
    page = client.get("/").text
    assert 'id="tab-logs"' in page
    assert 'id="log-view"' in page


def test_page_has_language_switch(client: TestClient) -> None:
    assert 'id="lang"' in client.get("/").text
    i18n = client.get("/static/i18n.js")
    assert i18n.status_code == 200
    assert '"zh-TW"' in i18n.text
    script = client.get("/static/app.js")
    assert 'from "./i18n.js"' in script.text
    assert script.headers["cache-control"] == "no-cache"
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/api/status").headers


# --- tvpilot serve / tvpilot logs --------------------------------------------------------------


def test_serve_opens_the_simulator_console(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tvpilot.web  # noqa: PLC0415

    seen: dict[str, Any] = {}

    def fake_run(state: WebState, **_: Any) -> None:
        seen["logs"] = TestClient(create_app(state)).get("/api/logs").json()

    monkeypatch.setattr(tvpilot.web, "run_server", fake_run)
    args = ["serve", "-d", "sim", "--specs", str(tmp_path), "--no-open"]
    result = runner.invoke(app, [*args, "--log-dir", str(tmp_path / "logs")])
    assert result.exit_code == 0, result.output
    assert [s["name"] for s in seen["logs"]["sessions"]] == ["simulator console"]
    assert list((tmp_path / "logs").glob("simulator-console-*.log"))


@pytest.fixture
def telnet_lines() -> Iterator[int]:
    server = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        conn, _ = server.accept()
        conn.sendall(b"boot ok\r\nE/AudioFlinger: underrun\r\nI/Player: started\r\n")
        conn.recv(1)  # stay open until the client leaves

    threading.Thread(target=serve, daemon=True).start()
    yield server.getsockname()[1]
    server.close()


def test_logs_command(telnet_lines: int, tmp_path: Path) -> None:
    output = tmp_path / "out.log"
    source = f"telnet://127.0.0.1:{telnet_lines}"
    args = ["logs", source, "--grep", "Audio|Player", "--duration", "1", "--no-timestamps"]
    result = runner.invoke(app, [*args, "-o", str(output)])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == ["E/AudioFlinger: underrun", "I/Player: started"]
    assert output.read_text().count("\n") == 2


def test_logs_command_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    assert runner.invoke(app, ["logs"]).exit_code == cli.EXIT_USAGE
    bad_grep = runner.invoke(app, ["logs", "telnet://x", "--grep", "("])
    assert "invalid --grep" in bad_grep.output
    assert runner.invoke(app, ["logs", "sim"]).exit_code == cli.EXIT_USAGE
    monkeypatch.setattr(cli, "list_serial_ports", lambda: [])
    assert "no serial ports found" in runner.invoke(app, ["logs", "--ports"]).output
    monkeypatch.setattr(cli, "list_serial_ports", lambda: [SerialPort("COM3", "USB Serial")])
    assert runner.invoke(app, ["logs", "--ports"]).output == "COM3  USB Serial\n"


# --- stopping the server -----------------------------------------------------------------------


def test_feeds_end_when_the_server_stops(client: TestClient, state: WebState) -> None:
    session_id = client.post("/api/logs", json={"source": "sim"}).json()["id"]
    state.closing.set()  # following feeds would otherwise never end
    assert client.get("/api/events").status_code == 200
    assert client.get(f"/api/logs/{session_id}/stream").status_code == 200


def test_ctrl_c_tells_feeds_to_end(state: WebState, monkeypatch: pytest.MonkeyPatch) -> None:
    import signal  # noqa: PLC0415

    import uvicorn  # noqa: PLC0415

    from tvpilot.web import run_server  # noqa: PLC0415

    seen: dict[str, Any] = {}

    def fake_run(self: uvicorn.Server, sockets: Any = None) -> None:
        seen["config"] = self.config
        self.handle_exit(signal.SIGINT, None)

    monkeypatch.setattr(uvicorn.Server, "run", fake_run)
    run_server(state, host="127.0.0.1", port=9)
    assert state.closing.is_set()
    assert seen["config"].timeout_graceful_shutdown == 3
