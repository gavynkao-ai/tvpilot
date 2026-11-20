"""Loop tests: a spec run several times in a row."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from tvpilot.cli import EXIT_FAILED, app
from tvpilot.spec.rounds import run_rounds
from tvpilot.spec.runner import RunResult, StepResult, StepStatus

runner = CliRunner()


def outcome(passed: bool, *, stopped: bool = False) -> RunResult:
    status = StepStatus.PASSED if passed else StepStatus.FAILED
    return RunResult("Spec", [StepResult(1, "press Home", status, 0.1)], stopped=stopped)


def test_all_rounds_run_and_are_counted() -> None:
    results = iter([outcome(True), outcome(False), outcome(True)])
    seen: list[tuple[int, int]] = []
    loop = run_rounds(lambda: next(results), 3, on_round=lambda n, t: seen.append((n, t)))
    assert seen == [(1, 3), (2, 3), (3, 3)]
    assert (loop.passed, loop.failed, loop.all_passed) == (2, 1, False)
    assert loop.first_failure is not None
    assert loop.first_failure[0] == 2
    assert loop.summary() == "2/3 rounds passed, first failure in round 2"


def test_stop_on_failure_and_stop_requests() -> None:
    results = iter([outcome(True), outcome(False), outcome(True)])
    loop = run_rounds(lambda: next(results), 3, stop_on_failure=True)
    assert len(loop.results) == 2
    assert (
        loop.summary()
        == "1/3 rounds passed, first failure in round 2 (stopped at the failure after 2)"
    )
    stopped = run_rounds(lambda: outcome(False, stopped=True), 5)
    assert (len(stopped.results), stopped.stopped, stopped.failed) == (1, True, 0)
    asked = run_rounds(lambda: outcome(True), 5, should_stop=lambda: True)
    assert asked.results == []
    with pytest.raises(ValueError, match="from 1 to 1000"):
        run_rounds(lambda: outcome(True), 0)


def test_cli_repeat(tmp_path: Path) -> None:
    spec = tmp_path / "home.yaml"
    spec.write_text("name: Home\nsteps:\n  - press: Home\n")
    result = runner.invoke(app, ["run", str(spec), "-d", "sim", "--repeat", "3"])
    assert result.exit_code == 0, result.output
    assert "Round 3 of 3" in result.output
    assert "3/3 rounds passed" in result.output
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: Bad\nsteps:\n  - assert_app: MusicBox\n    timeout: 0\n")
    report = tmp_path / "report.html"
    failed = runner.invoke(
        app,
        [
            "run",
            str(bad),
            "-d",
            "sim",
            "--repeat",
            "5",
            "--stop-on-failure",
            "--report",
            str(report),
        ],
    )
    assert failed.exit_code == EXIT_FAILED
    assert (
        "0/5 rounds passed, first failure in round 1 (stopped at the failure after 1)"
        in failed.output
    )
    assert "(round 1)" in failed.output
    assert report.is_file()
