"""Run every example spec against the simulator through the real ECP client."""

from pathlib import Path

import pytest

from tvpilot.agent import AgentSettings, VisionAgent
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import Screen, SimulatedTV
from tvpilot.llm import ScriptedModel
from tvpilot.spec import Runner, StepStatus, load_spec
from tvpilot.video import SimulatorFrameSource

EXAMPLES = sorted((Path(__file__).parents[2] / "examples" / "specs").glob("*.yaml"))


def test_examples_exist() -> None:
    assert EXAMPLES


DETERMINISTIC = [path for path in EXAMPLES if not load_spec(path).needs_vision]


@pytest.mark.parametrize("path", DETERMINISTIC, ids=lambda path: path.stem)
def test_example_passes(path: Path, roku: RokuDevice) -> None:
    result = Runner(roku, sleep=lambda _: None).run(load_spec(path))
    assert result.passed, [step for step in result.steps if step.message]


def test_picture_mode_example_changes_setting(roku: RokuDevice, tv: SimulatedTV) -> None:
    spec = load_spec(Path(__file__).parents[2] / "examples" / "specs" / "picture_mode.yaml")
    Runner(roku, sleep=lambda _: None).run(spec)
    assert tv.selections == {"Picture mode": "Vivid"}
    assert tv.screen is Screen.HOME


def test_ai_example_with_scripted_model(roku: RokuDevice, tv: SimulatedTV) -> None:
    """The full vision pipeline (render -> JPEG -> model -> keys -> ECP) with canned replies."""

    def act(*keys: str) -> dict[str, object]:
        return {"observation": "screen", "reasoning": "r", "action": "press", "keys": list(keys)}

    model = ScriptedModel(
        [
            act("Down", "Right", "Select"),
            act("Down", "Select"),
            act("Select"),
            act("Down", "Down", "Select"),
            {"observation": "Movie selected", "reasoning": "done", "action": "done"},
            {"passed": True, "reason": "Movie is current"},
            {"passed": True, "reason": "home"},
        ]
    )
    settings = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0)
    agent = VisionAgent(
        roku, SimulatorFrameSource(tv), model, settings=settings, sleep=lambda _: None
    )
    spec = load_spec(Path(__file__).parents[2] / "examples" / "specs" / "ai_picture_mode.yaml")
    result = Runner(roku, agent=agent, sleep=lambda _: None).run(spec)
    assert [step.status for step in result.steps] == [StepStatus.PASSED] * 5
    assert tv.selections == {"Picture mode": "Movie"}
