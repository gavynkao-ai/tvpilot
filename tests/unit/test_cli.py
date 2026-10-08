from pathlib import Path

import pytest
from typer.testing import CliRunner

from tvpilot import __version__, cli
from tvpilot.cli import app
from tvpilot.devices.discovery import DiscoveredDevice
from tvpilot.devices.simulator import SimulatorServer

runner = CliRunner()


def test_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"tvpilot {__version__}"


def test_doctor() -> None:
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "OK" in result.stdout


def test_no_args_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "Usage" in result.output


def test_run_passing_spec(tmp_path: Path) -> None:
    spec = tmp_path / "ok.yaml"
    spec.write_text("name: Open app\nsteps:\n  - launch: MusicBox\n  - assert_app: MusicBox\n")
    result = runner.invoke(app, ["run", str(spec), "--device", "sim"])
    assert result.exit_code == 0, result.output
    assert "PASS   1. launch MusicBox" in result.output
    assert "2/2 steps passed" in result.output


def test_run_failing_spec(tmp_path: Path) -> None:
    spec = tmp_path / "fail.yaml"
    spec.write_text("name: Wrong app\nsteps:\n  - assert_app: MusicBox\n  - press: Home\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "sim"])
    assert result.exit_code == cli.EXIT_FAILED
    assert "FAIL   1. assert app is MusicBox" in result.output
    assert "home screen is showing" in result.output
    assert "SKIP   2. press Home" in result.output
    assert "0/2 steps passed" in result.output


def test_run_invalid_spec(tmp_path: Path) -> None:
    spec = tmp_path / "bad.yaml"
    spec.write_text("name: Bad\nsteps:\n  - press: Hom\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "sim"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "did you mean 'Home'" in result.output


def test_device_option_reads_environment(tmp_path: Path) -> None:
    spec = tmp_path / "ok.yaml"
    spec.write_text("name: Env\nsteps:\n  - press: Home\n")
    result = runner.invoke(app, ["run", str(spec)], env={"TVPILOT_DEVICE": "sim"})
    assert result.exit_code == 0, result.output


def test_apps_and_info_on_simulator() -> None:
    apps = runner.invoke(app, ["apps", "-d", "sim"])
    assert apps.exit_code == 0
    assert "1002  TubeView" in apps.output
    info = runner.invoke(app, ["info", "-d", "sim"])
    assert "Model     SIM-1" in info.output


def test_commands_against_external_simulator() -> None:
    with SimulatorServer() as server:
        address = f"{server.host}:{server.port}"
        result = runner.invoke(app, ["press", "Right", "Select", "-d", address])
        assert result.exit_code == 0, result.output
        assert server.tv.describe() == "App TubeView is open (paused)."


@pytest.mark.parametrize("command", [["press", "Home"], ["apps"], ["info"]])
def test_unreachable_device_is_reported(command: list[str]) -> None:
    with SimulatorServer() as server:
        address = f"{server.host}:{server.port}"
    result = runner.invoke(app, [*command, "-d", address])
    assert result.exit_code == cli.EXIT_FAILED
    assert "cannot reach Roku" in result.output


def test_press_unknown_key() -> None:
    result = runner.invoke(app, ["press", "Teleport", "-d", "sim"])
    assert result.exit_code == cli.EXIT_FAILED
    assert "unknown remote key" in result.output


@pytest.mark.parametrize(
    ("address", "expected"),
    [("192.168.1.5", ("192.168.1.5", 8060)), ("tv.local:9000", ("tv.local", 9000))],
)
def test_split_address(address: str, expected: tuple[str, int]) -> None:
    assert cli._split_address(address) == expected


def test_discover(monkeypatch: pytest.MonkeyPatch) -> None:
    found = [DiscoveredDevice("10.0.0.7", 8060, "uuid:roku:ecp:ABC")]
    monkeypatch.setattr(cli, "discover", lambda timeout: found)
    result = runner.invoke(app, ["discover", "--timeout", "0.1"])
    assert result.exit_code == 0
    assert "10.0.0.7:8060  uuid:roku:ecp:ABC" in result.output


def test_discover_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "discover", lambda timeout: [])
    result = runner.invoke(app, ["discover"])
    assert result.exit_code == cli.EXIT_FAILED
    assert "no Roku devices found" in result.output
