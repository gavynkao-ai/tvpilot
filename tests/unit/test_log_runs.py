"""Debug logs in runs: per-step capture, fail_on_log, reports, and the assistant's context."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.chat import describe_run
from tvpilot.cli import app
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole
from tvpilot.logs import LogSession
from tvpilot.report import render_report
from tvpilot.spec import Runner, SpecError, StepStatus, dump_spec, parse_spec

runner = CliRunner()


@pytest.fixture
def console(tv: SimulatedTV) -> Iterator[LogSession]:
    with LogSession(SimulatorConsole(tv), name="uart") as session:
        assert session.wait_connected(5)
        yield session


def wait_for_line(session: LogSession, cursor: int, text: str) -> None:
    deadline = time.monotonic() + 5
    while not any(text in line.text for line in session.lines_since(cursor)):
        assert time.monotonic() < deadline, f"the console never printed {text!r}"
        time.sleep(0.005)


class EchoDevice:
    """Wraps the device so each key press waits until the console has printed it."""

    def __init__(self, device: RokuDevice, session: LogSession) -> None:
        self.device = device
        self.session = session

    def __getattr__(self, name: str) -> object:
        return getattr(self.device, name)

    def press(self, key: str) -> None:
        cursor = self.session.next_id
        self.device.press(key)
        wait_for_line(self.session, cursor, f"key {key}")


def test_steps_keep_their_log_lines(roku: RokuDevice, console: LogSession) -> None:
    spec = parse_spec({"name": "Keys", "steps": [{"press": "Right"}, {"press": "Select"}]})
    device = EchoDevice(roku, console)
    result = Runner(device, logs=[console], sleep=lambda _: None).run(spec)  # type: ignore[arg-type]
    assert result.passed
    first, second = (step.logs for step in result.steps)
    assert [line.text.split("] ")[1] for line in first] == ["input: key Right"]
    assert "input: key Select" in second[0].text
    assert all(line.source == "uart" for line in first + second)


def test_fail_on_log_fails_the_step(roku: RokuDevice, console: LogSession) -> None:
    spec = parse_spec(
        {
            "name": "No crashes",
            "fail_on_log": ["Kernel panic", "segfault"],
            "steps": [{"press": "Right"}, {"press": "Select"}, {"press": "Home"}],
        }
    )

    class CrashingDevice(EchoDevice):
        def press(self, key: str) -> None:
            if key == "Select":
                cursor = self.session.next_id
                self.session.send("crash")
                wait_for_line(self.session, cursor, "Kernel panic")
            super().press(key)

    device = CrashingDevice(roku, console)
    result = Runner(device, logs=[console], sleep=lambda _: None).run(spec)  # type: ignore[arg-type]
    statuses = [step.status for step in result.steps]
    assert statuses == [StepStatus.PASSED, StepStatus.FAILED, StepStatus.SKIPPED]
    assert result.steps[1].message.startswith("log (uart) matched 'Kernel panic': [")

    html = render_report(result)
    assert "<details open><summary>Log: " in html
    assert "Kernel panic" in html
    assert '<span class="tx">' in html  # the command we sent

    context = describe_run(result).text
    assert "Debug log while step 2 ran" in context
    assert "[uart] > crash" in context


def test_fail_on_log_needs_a_log_source(roku: RokuDevice) -> None:
    spec = parse_spec(
        {"name": "Logs", "fail_on_log": ["panic"], "steps": [{"press": "Home"}, {"wait": 1}]}
    )
    result = Runner(roku, sleep=lambda _: None).run(spec)
    assert [step.status for step in result.steps] == [StepStatus.FAILED, StepStatus.SKIPPED]
    assert "no log source is open" in result.steps[0].message


def test_fail_on_log_validation_and_dump() -> None:
    spec = parse_spec({"name": "x", "fail_on_log": ["panic", "FATAL"], "steps": [{"wait": 1}]})
    assert "fail_on_log:\n- panic\n- FATAL\n" in dump_spec(spec)
    with pytest.raises(SpecError, match="invalid regular expression"):
        parse_spec({"name": "x", "fail_on_log": ["(unclosed"], "steps": [{"wait": 1}]})
    with pytest.raises(SpecError, match="cannot be empty"):
        parse_spec({"name": "x", "fail_on_log": [""], "steps": [{"wait": 1}]})


def test_report_with_several_sources_names_them(roku: RokuDevice, tv: SimulatedTV) -> None:
    with (
        LogSession(SimulatorConsole(tv), name="uart") as uart,
        LogSession(SimulatorConsole(tv), name="ssh") as ssh,
    ):
        uart.wait_connected(5)
        ssh.wait_connected(5)
        spec = parse_spec({"name": "Two", "steps": [{"press": "Right"}]})
        device = EchoDevice(EchoDevice(roku, uart), ssh)  # type: ignore[arg-type]
        result = Runner(device, logs=[uart, ssh], sleep=lambda _: None).run(spec)  # type: ignore[arg-type]
    html = render_report(result)
    assert "[uart]" in html
    assert "[ssh]" in html
    assert "<details><summary>Log: 2 lines</summary>" in html


# --- CLI ---------------------------------------------------------------------------------------


def test_run_with_log_option(tmp_path: Path) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text("name: Logs\nfail_on_log: [Kernel panic]\nsteps:\n  - press: Right\n")
    report = tmp_path / "report.html"
    result = runner.invoke(app, ["run", str(spec), "-d", "sim", "--log", "sim", "-r", str(report)])
    assert result.exit_code == 0, result.output
    assert "1/1 steps passed" in result.output


def test_run_with_fail_on_log_needs_log_option(tmp_path: Path) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text("name: Logs\nfail_on_log: [panic]\nsteps:\n  - press: Right\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "sim"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "add --log SOURCE" in result.output


def test_sim_log_needs_sim_device(tmp_path: Path) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Right\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "127.0.0.1:1", "--log", "sim"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "--log sim needs --device sim" in result.output


def test_bad_log_source(tmp_path: Path) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Right\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "sim", "--log", "ftp://x"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "unknown log source" in result.output


def test_unreachable_log_source_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Long enough for the refusal: Windows retries a refused connection for about 2 seconds.
    # The wait ends as soon as the first attempt fails, so this does not slow other systems.
    monkeypatch.setattr(cli, "LOG_CONNECT_WAIT", 10)
    spec = tmp_path / "spec.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Right\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "sim", "--log", "telnet://127.0.0.1:1"])
    assert result.exit_code == 0, result.output
    assert "Log telnet 127.0.0.1:1: cannot connect" in result.output
    assert "retrying in the background" in result.output
