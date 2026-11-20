from functools import partial
from pathlib import Path
from typing import Any

import pytest
import typer
from fastapi.testclient import TestClient
from PIL import Image
from typer.testing import CliRunner

from tvpilot import __version__, cli
from tvpilot.agent import AgentSettings, VisionAgent
from tvpilot.cli import app
from tvpilot.devices.discovery import DiscoveredDevice
from tvpilot.devices.simulator import SimulatorServer
from tvpilot.llm import ScriptedModel
from tvpilot.record import Recorder
from tvpilot.spec import load_spec
from tvpilot.web import WebState, create_app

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
    spec.write_text(
        "name: Wrong app\nsteps:\n  - assert_app: MusicBox\n    timeout: 0\n  - press: Home\n"
    )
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
def test_unreachable_device_is_reported(
    command: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tvpilot.devices.roku.RETRY_DELAYS", ())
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


# --- vision commands -----------------------------------------------------------------------

AI_SPEC = "name: AI\nsteps:\n  - goal: Open Settings\n    max_steps: 3\n"


def use_model(monkeypatch: pytest.MonkeyPatch, replies: list[Any]) -> None:
    """Swap both model loaders for canned replies, and skip the agent's settle waits."""
    monkeypatch.setattr(cli, "load_model", lambda model=None: ScriptedModel(replies))
    monkeypatch.setattr(cli, "load_text_model", lambda model=None: ScriptedModel(replies))
    fast = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0)
    monkeypatch.setattr(cli, "VisionAgent", partial(VisionAgent, settings=fast))


def test_ai_spec_without_api_key(tmp_path: Path) -> None:
    spec = tmp_path / "ai.yaml"
    spec.write_text(AI_SPEC)
    result = runner.invoke(app, ["run", str(spec), "-d", "sim"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "set GEMINI_API_KEY" in result.output


def test_ai_spec_on_real_device_needs_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_model(monkeypatch, [])
    spec = tmp_path / "ai.yaml"
    spec.write_text(AI_SPEC)
    with SimulatorServer() as server:
        result = runner.invoke(app, ["run", str(spec), "-d", f"{server.host}:{server.port}"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "AI steps need to see the screen" in result.output


def test_goal_command_with_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_model(
        monkeypatch,
        [
            {
                "observation": "Home",
                "reasoning": "r",
                "action": "press",
                "keys": ["Down", "Right", "Select"],
            },
            {"observation": "Settings menu", "reasoning": "visible", "action": "done"},
        ],
    )
    report = tmp_path / "report.html"
    result = runner.invoke(app, ["goal", "Open Settings", "-d", "sim", "--report", str(report)])
    assert result.exit_code == 0, result.output
    assert "turn 1: press Down, Right, Select" in result.output
    assert "PASS   1. goal: Open Settings" in result.output
    assert "240 tokens" in result.output
    assert "Goal: Open Settings" in report.read_text(encoding="utf-8")


def test_goal_against_external_simulator_screen_url(monkeypatch: pytest.MonkeyPatch) -> None:
    use_model(monkeypatch, [{"observation": "Home", "reasoning": "ok", "action": "done"}])
    with SimulatorServer() as server:
        address = f"{server.host}:{server.port}"
        url = f"http://{address}/sim/screenshot.png"
        result = runner.invoke(app, ["goal", "Look", "-d", address, "--screen", url])
    assert result.exit_code == 0, result.output


def test_bad_screen_option(monkeypatch: pytest.MonkeyPatch) -> None:
    use_model(monkeypatch, [])
    result = runner.invoke(app, ["goal", "x", "-d", "sim", "--screen", "webcam"])
    assert result.exit_code == cli.EXIT_FAILED
    assert "--screen must be a capture card index or an http(s) URL" in result.output


def test_retry_notice_is_printed(capsys: pytest.CaptureFixture[str]) -> None:
    cli._print_retry(33, "HTTP 429: Quota exceeded")
    assert "waiting 33s to retry (HTTP 429: Quota exceeded)" in capsys.readouterr().out


def test_screenshot_command(tmp_path: Path) -> None:
    out = tmp_path / "shot.png"
    result = runner.invoke(app, ["screenshot", "-d", "sim", "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert Image.open(out).size == (1280, 720)


def test_screenshot_needs_a_screen() -> None:
    with SimulatorServer() as server:
        result = runner.invoke(app, ["screenshot", "-d", f"{server.host}:{server.port}"])
    assert result.exit_code == cli.EXIT_USAGE
    assert "no screen source" in result.output


# --- recording and generation --------------------------------------------------------------


def press_keys(monkeypatch: pytest.MonkeyPatch, keys: list[str]) -> None:
    pending = iter(keys)
    monkeypatch.setattr(typer, "getchar", lambda: next(pending))


def test_record_without_ai(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    press_keys(monkeypatch, ["\x1b[B", "\x1b[C", "\r", "q"])
    out = tmp_path / "session"
    result = runner.invoke(app, ["record", "-d", "sim", "-o", str(out), "--no-ai"])
    assert result.exit_code == 0, result.output
    assert "Down  →  Home screen" in result.output
    assert "Recorded 3 keys" in result.output
    spec = load_spec(out / "spec.yaml")
    assert spec.name == "Recorded: session"
    assert [step.label() for step in spec.steps] == ["press Down", "press Right", "press Select"]
    assert (out / "recording.json").exists()
    assert "tvpilot run" in result.output


def test_record_falls_back_without_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    press_keys(monkeypatch, ["h", "q"])
    spec_path = tmp_path / "custom.yaml"
    result = runner.invoke(
        app, ["record", "-d", "sim", "-o", str(tmp_path / "r"), "--spec", str(spec_path)]
    )
    assert result.exit_code == 0, result.output
    assert "No API key: writing a key-exact spec" in result.output
    assert spec_path.exists()


def test_record_into_existing_directory(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    result = runner.invoke(app, ["record", "-d", "sim", "-o", str(tmp_path)])
    assert result.exit_code == cli.EXIT_FAILED
    assert "not empty" in result.output


def test_record_with_no_keys_and_no_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    press_keys(monkeypatch, ["q"])
    result = runner.invoke(app, ["record", "-d", "sim", "-o", str(tmp_path / "r")])
    assert result.exit_code == cli.EXIT_USAGE
    assert "no keys were recorded" in result.output


def test_generate_from_recording_with_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    press_keys(monkeypatch, ["\x1b[C", "\r", "q"])
    rec = tmp_path / "rec"
    assert runner.invoke(app, ["record", "-d", "sim", "-o", str(rec), "--no-ai"]).exit_code == 0
    reply = {
        "name": "Open TubeView",
        "steps": [{"press": "Right"}, {"press": "Select"}, {"assert_screen": "TubeView open"}],
    }
    use_model(monkeypatch, [reply])
    out = tmp_path / "ai.yaml"
    result = runner.invoke(app, ["generate", str(rec), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert "Writing the spec with scripted" in result.output
    assert load_spec(out).name == "Open TubeView"


def test_generate_notes_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    press_keys(monkeypatch, ["\r", "q"])
    rec = tmp_path / "rec"
    runner.invoke(app, ["record", "-d", "sim", "-o", str(rec), "--no-ai"])
    use_model(monkeypatch, ["{}", "{}"])
    result = runner.invoke(app, ["generate", str(rec), "-o", str(tmp_path / "s.yaml")])
    assert result.exit_code == 0, result.output
    assert "Note: used the recorded keys without AI checkpoints" in result.output


def test_generate_goals_without_frames_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = tmp_path / "rec"
    Recorder(rec).finish(1.0)
    use_model(monkeypatch, [])
    result = runner.invoke(app, ["generate", str(rec), "-o", str(tmp_path / "s.yaml")])
    assert result.exit_code == cli.EXIT_FAILED
    assert "needs screen frames" in result.output


def test_generate_from_video(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    video = tmp_path / "clip.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter.fourcc(*"mp4v"), 10, (160, 90))
    for level in [0] * 10 + [220] * 10:
        writer.write(np.full((90, 160, 3), level, dtype=np.uint8))
    writer.release()

    reply = {"name": "From video", "steps": [{"goal": "Open the app"}]}
    use_model(monkeypatch, [reply])
    out = tmp_path / "v.yaml"
    result = runner.invoke(app, ["generate", str(video), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert load_spec(out).steps[0].label() == "goal: Open the app"

    no_ai = runner.invoke(app, ["generate", str(video), "-o", str(out), "--no-ai"])
    assert no_ai.exit_code == cli.EXIT_USAGE


def test_generate_bad_source(tmp_path: Path) -> None:
    result = runner.invoke(app, ["generate", str(tmp_path), "-o", str(tmp_path / "s.yaml")])
    assert result.exit_code == cli.EXIT_FAILED
    assert "not a recording" in result.output


def test_edit_shows_diff_and_saves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = tmp_path / "s.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Home\n")
    use_model(monkeypatch, [{"name": "x", "steps": [{"press": "Home"}, {"press": "Down"}]}])
    result = runner.invoke(app, ["edit", str(spec), "add Down", "--yes"])
    assert result.exit_code == 0, result.output
    assert "+- press: Down" in result.output
    assert len(load_spec(spec).steps) == 2


def test_edit_can_be_declined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = tmp_path / "s.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Home\n")
    use_model(monkeypatch, [{"name": "x", "steps": [{"press": "Back"}]}])
    result = runner.invoke(app, ["edit", str(spec), "use Back"], input="n\n")
    assert result.exit_code == 0
    assert "press: Home" in spec.read_text()


def test_edit_without_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = tmp_path / "s.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Home\n")
    use_model(monkeypatch, [{"name": "x", "steps": [{"press": "Home"}]}])
    result = runner.invoke(app, ["edit", str(spec), "nothing"])
    assert "No changes." in result.output


@pytest.mark.parametrize(
    ("setup", "message", "code"),
    [
        ("name: x\nsteps: []\n", "invalid spec", cli.EXIT_USAGE),
        ("name: x\nsteps:\n  - press: Home\n", "this needs a model", cli.EXIT_USAGE),
    ],
)
def test_edit_errors(tmp_path: Path, setup: str, message: str, code: int) -> None:
    spec = tmp_path / "s.yaml"
    spec.write_text(setup)
    result = runner.invoke(app, ["edit", str(spec), "x"])
    assert result.exit_code == code
    assert message in result.output


def test_edit_model_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = tmp_path / "s.yaml"
    spec.write_text("name: x\nsteps:\n  - press: Home\n")
    use_model(monkeypatch, [])
    result = runner.invoke(app, ["edit", str(spec), "x"])
    assert result.exit_code == cli.EXIT_FAILED
    assert "model error" in result.output


# --- web UI ------------------------------------------------------------------------------------


def capture_server(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    import tvpilot.web  # noqa: PLC0415

    started: dict[str, Any] = {}

    def fake_run(state: WebState, *, host: str, port: int) -> None:
        application = create_app(state)
        started.update(app=application, host=host, port=port, state=state)
        started["status"] = TestClient(application).get("/api/status")

    monkeypatch.setattr(tvpilot.web, "run_server", fake_run)
    return started


def test_serve_on_localhost(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = capture_server(monkeypatch)
    args = ["serve", "-d", "sim", "--specs", str(tmp_path), "--port", "9999", "--no-open"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "TVPilot is running at http://localhost:9999/  " in result.output
    assert started["host"] == "127.0.0.1"
    assert started["status"].json()["has_screen"] is True


def test_serve_beyond_localhost_needs_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = capture_server(monkeypatch)
    args = ["serve", "-d", "sim", "--specs", str(tmp_path), "--host", "0.0.0.0", "--no-open"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "anyone with this URL can control the TV" in result.output
    assert "http://0.0.0.0:8000/?token=" in result.output
    assert started["status"].status_code == 401
