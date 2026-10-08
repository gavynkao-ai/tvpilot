"""Run every example spec against the simulator through the real ECP client."""

from pathlib import Path

import pytest

from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import Screen, SimulatedTV
from tvpilot.spec import Runner, load_spec

EXAMPLES = sorted((Path(__file__).parents[2] / "examples" / "specs").glob("*.yaml"))


def test_examples_exist() -> None:
    assert EXAMPLES


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_example_passes(path: Path, roku: RokuDevice) -> None:
    result = Runner(roku, sleep=lambda _: None).run(load_spec(path))
    assert result.passed, [step for step in result.steps if step.message]


def test_picture_mode_example_changes_setting(roku: RokuDevice, tv: SimulatedTV) -> None:
    spec = load_spec(Path(__file__).parents[2] / "examples" / "specs" / "picture_mode.yaml")
    Runner(roku, sleep=lambda _: None).run(spec)
    assert tv.selections == {"Picture mode": "Vivid"}
    assert tv.screen is Screen.HOME
