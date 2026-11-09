"""Saved console commands: the store, sending them, and the web UI's and CLI's commands."""

import json
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole
from tvpilot.logs import Command, CommandError, CommandStore, LogError, LogSession, send_command
from tvpilot.logs.commands import MAX_COMMANDS, checked
from tvpilot.web import WebState, create_app

runner = CliRunner()


@pytest.fixture
def store(tmp_path: Path) -> CommandStore:
    return CommandStore(tmp_path / "data" / "commands.json")


def test_saves_in_order_and_survives_a_restart(store: CommandStore) -> None:
    assert store.all() == []
    store.save(checked("State", "state"))
    store.save(checked("Apps", "apps\nkeys\n"))
    again = CommandStore(store.path)
    assert again.all() == [Command("State", "state"), Command("Apps", "apps\nkeys")]
    assert again.get("Apps").lines == ["apps", "keys"]
    assert json.loads(store.path.read_text(encoding="utf-8"))["commands"][0]["name"] == "State"


def test_edits_renames_and_deletes(store: CommandStore) -> None:
    store.save(checked("A", "one"))
    store.save(checked("B", "two"))
    store.save(checked("A", "uno"))  # same name: changed in place
    assert store.all() == [Command("A", "uno"), Command("B", "two")]
    store.save(checked("C", "tres"), replace="A")  # renamed, keeping its place
    assert [c.name for c in store.all()] == ["C", "B"]
    with pytest.raises(CommandError, match="already"):
        store.save(checked("B", "x"), replace="C")
    assert store.delete("C") == [Command("B", "two")]
    with pytest.raises(CommandError, match="no saved command"):
        store.delete("C")
    with pytest.raises(CommandError, match="no saved command"):
        store.get("C")


@pytest.mark.parametrize(
    ("name", "text", "problem"),
    [
        ("", "x", "name"),
        (" ", "x", "name"),
        ("x" * 41, "x", "name"),
        ("a\nb", "x", "one line"),
        ("A", "x" * 1001, "characters"),
        ("A", "\n".join(["x"] * 21), "lines"),
    ],
)
def test_rejects_bad_commands(name: str, text: str, problem: str) -> None:
    with pytest.raises(CommandError, match=problem):
        checked(name, text)


def test_an_empty_command_sends_enter() -> None:
    assert checked(" Enter ", "").lines == [""]
    assert checked("Enter", "").name == "Enter"


def test_limits_how_many_are_saved(store: CommandStore) -> None:
    for n in range(MAX_COMMANDS):
        store.save(checked(f"c{n}", "x"))
    with pytest.raises(CommandError, match="at most"):
        store.save(checked("one more", "x"))
    store.save(checked("c0", "changed"))  # changing one is still fine


def test_unreadable_file(store: CommandStore) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(CommandError, match="cannot read"):
        store.all()


@pytest.fixture
def console(tv: SimulatedTV) -> Iterator[LogSession]:
    with LogSession(SimulatorConsole(tv)) as session:
        assert session.wait_connected(5)
        yield session


def received(session: LogSession, text: str) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if any(text in line.text for line in session.lines_since(0) if line.kind == "rx"):
            return True
        time.sleep(0.02)
    return False


def test_send_command_sends_each_line(console: LogSession) -> None:
    pauses: list[float] = []
    send_command(console, Command("Two", "state\napps"), delay=0.3, sleep=pauses.append)
    sent = [line.text for line in console.lines_since(0) if line.kind == "tx"]
    assert sent == ["state", "apps"]
    assert pauses == [0.3]
    assert received(console, "Home screen")


def test_send_command_needs_a_connection(console: LogSession) -> None:
    console.close()
    with pytest.raises(LogError, match="not connected"):
        send_command(console, Command("State", "state"))


# --- web ---------------------------------------------------------------------------------------


@pytest.fixture
def web(
    tmp_path: Path, tv: SimulatedTV, roku: RokuDevice, store: CommandStore, console: LogSession
) -> tuple[TestClient, WebState, int]:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        sleep=lambda _: None,
        commands=store,
    )
    session_id = state.logs.adopt(console)
    return TestClient(create_app(state)), state, session_id


def test_web_saves_runs_and_deletes(web: tuple[TestClient, WebState, int]) -> None:
    client, state, session_id = web
    listed = client.get("/api/logs/commands").json()
    assert listed == {"commands": [], "path": str(state.commands.path)}  # type: ignore[union-attr]

    saved = client.put("/api/logs/commands", json={"name": "Look", "text": "state\nkeys"})
    assert saved.json()["commands"] == [{"name": "Look", "text": "state\nkeys"}]
    renamed = client.put(
        "/api/logs/commands", json={"name": "Peek", "text": "state", "replace": "Look"}
    )
    assert renamed.json()["commands"] == [{"name": "Peek", "text": "state"}]

    assert client.post(f"/api/logs/{session_id}/run", json={"name": "Peek"}).json() == {"ok": True}
    session = state.logs.get(session_id)
    assert [line.text for line in session.lines_since(0) if line.kind == "tx"] == ["state"]
    assert received(session, "Home screen")

    assert client.delete("/api/logs/commands/Peek").json()["commands"] == []
    assert client.delete("/api/logs/commands/Peek").status_code == 404


def test_web_rejects_and_reports(web: tuple[TestClient, WebState, int]) -> None:
    client, state, session_id = web
    response = client.put("/api/logs/commands", json={"name": " ", "text": "x"})
    assert response.status_code == 400
    assert "name" in response.json()["detail"]
    assert client.post(f"/api/logs/{session_id}/run", json={"name": "nope"}).status_code == 404
    assert client.post("/api/logs/99/run", json={"name": "nope"}).status_code == 404

    client.put("/api/logs/commands", json={"name": "State", "text": "state"})
    state.logs.get(session_id).close()
    response = client.post(f"/api/logs/{session_id}/run", json={"name": "State"})
    assert response.status_code == 409


def test_web_without_saved_commands(web: tuple[TestClient, WebState, int]) -> None:
    client, state, _ = web
    state.commands = None
    assert client.get("/api/logs/commands").status_code == 404


def test_web_unreadable_file(web: tuple[TestClient, WebState, int]) -> None:
    client, state, _ = web
    path = state.commands.path  # type: ignore[union-attr]
    path.parent.mkdir(parents=True)
    path.write_text("[]", encoding="utf-8")
    response = client.get("/api/logs/commands")
    assert response.status_code == 500
    assert "cannot read" in response.json()["detail"]


# --- CLI ---------------------------------------------------------------------------------------


def test_cli_add_list_remove(tmp_path: Path) -> None:
    data = ["--data-dir", str(tmp_path)]
    assert "No saved commands yet" in runner.invoke(cli.app, ["commands", "list", *data]).output
    result = runner.invoke(cli.app, ["commands", "add", "Look", "state\nkeys", *data])
    assert result.exit_code == 0, result.output
    assert "Look:  state ⏎ keys" in runner.invoke(cli.app, ["commands", "list", *data]).output
    assert runner.invoke(cli.app, ["commands", "add", " ", "x", *data]).exit_code == 2
    assert runner.invoke(cli.app, ["commands", "remove", "Look", *data]).exit_code == 0
    assert runner.invoke(cli.app, ["commands", "remove", "Look", *data]).exit_code == 1


def test_cli_list_unreadable_file(tmp_path: Path) -> None:
    (tmp_path / "commands.json").write_text("nope", encoding="utf-8")
    result = runner.invoke(cli.app, ["commands", "list", "--data-dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "cannot read" in result.output


def test_logs_run_sends_saved_commands(tmp_path: Path) -> None:
    store = CommandStore(tmp_path / "commands.json")
    store.save(checked("Hello", "hello\nworld"))
    args = ["logs", "serial:loop://", "--run", "Hello", "--duration", "1"]
    result = runner.invoke(cli.app, [*args, "--data-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "> hello" in result.output
    assert "> world" in result.output


def test_logs_run_unknown_command(tmp_path: Path) -> None:
    args = ["logs", "serial:loop://", "--run", "Nope", "--data-dir", str(tmp_path)]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 2
    assert "no saved command" in result.output
