from datetime import UTC, datetime
from pathlib import Path

from tvpilot.agent import AgentTurn
from tvpilot.llm import Usage
from tvpilot.report import render_report, write_report
from tvpilot.spec import RunResult, StepResult, StepStatus

JPEG = b"\xff\xd8fake"


def sample() -> RunResult:
    turn = AgentTurn(
        1,
        JPEG,
        "Home <screen>",
        "go right",
        "press Right",
        1.2,
        Usage(1000, 50),
        note="The screen is black",
    )
    return RunResult(
        "Spec & <name>",
        [
            StepResult(1, "press Home", StepStatus.PASSED, 0.01, screenshot=JPEG),
            StepResult(
                2,
                "goal: open <Settings>",
                StepStatus.FAILED,
                9.5,
                "agent gave up",
                turns=(turn,),
                usage=Usage(1000, 50),
            ),
            StepResult(3, "press Back", StepStatus.SKIPPED),
        ],
    )


def test_report_contents() -> None:
    html = render_report(
        sample(), device="sim", model="gemini-x", generated=datetime(2026, 10, 7, tzinfo=UTC)
    )
    assert html.startswith("<!doctype html>")
    assert "<title>Spec &amp; &lt;name&gt; · TVPilot</title>" in html
    assert "FAILED · 1/3 steps" in html
    assert "device sim" in html
    assert "model gemini-x" in html
    assert "1,050 tokens" in html
    assert "goal: open &lt;Settings&gt;" in html
    assert "Home &lt;screen&gt;" in html
    assert "<details open><summary>Agent trace: 1 turn · 1,050 tokens" in html
    assert "<code>press Right</code>" in html
    assert "The screen is black" in html
    assert html.count("data:image/jpeg;base64,") == 2
    assert "prefers-color-scheme: dark" in html


def test_passing_report_collapses_traces(tmp_path: Path) -> None:
    turn = AgentTurn(1, JPEG, "ok", "", "pass", 1.0, Usage())
    result = RunResult("ok", [StepResult(1, "check", StepStatus.PASSED, 1.0, turns=(turn,))])
    path = tmp_path / "out" / "report.html"
    write_report(path, result)
    html = path.read_text(encoding="utf-8")
    assert "PASSED · 1/1 steps" in html
    assert "<details><summary>Agent trace: 1 turn</summary>" in html
    assert "Thought:" not in html
