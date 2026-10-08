from pathlib import Path

import pytest

from tvpilot.spec import SpecError, load_spec, parse_spec
from tvpilot.spec.models import AssertAppStep, LaunchStep, PressStep, TypeStep, WaitStep


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "spec.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_all_step_types(tmp_path: Path) -> None:
    spec = load_spec(
        write(
            tmp_path,
            """
name: Everything
steps:
  - press: ok
  - press: Down
    repeat: 3
    interval: 0.1
    name: Move down three rows
  - wait: 1.5
  - launch: TubeView
  - type: hello
  - assert_app: TubeView
""",
        )
    )
    assert spec.name == "Everything"
    assert [type(step) for step in spec.steps] == [
        PressStep,
        PressStep,
        WaitStep,
        LaunchStep,
        TypeStep,
        AssertAppStep,
    ]
    assert [step.label() for step in spec.steps] == [
        "press Select",
        "Move down three rows",
        "wait 1.5s",
        "launch TubeView",
        "type 'hello'",
        "assert app is TubeView",
    ]


def test_steps_can_be_built_from_models() -> None:
    spec = parse_spec({"name": "Models", "steps": [PressStep(press="Home")]})
    assert spec.steps[0].label() == "press Home"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (["press: Home"], "expected a mapping"),
        ({"steps": [{"press": "Home"}]}, "name: Field required"),
        ({"name": "x", "steps": []}, "steps: List should have at least 1 item"),
        ({"name": "x", "steps": [{"jump": 1}]}, "step 1: a step needs exactly one action"),
        ({"name": "x", "steps": [{"press": "Up", "wait": 1}]}, "step 1: a step needs exactly"),
        ({"name": "x", "steps": ["Home"]}, "step 1: a step needs exactly one action"),
        ({"name": "x", "steps": [{"press": "Hom"}]}, "step 1 (press): Value error, unknown"),
        ({"name": "x", "steps": [{"press": "Up", "repeat": 0}]}, "step 1 (repeat): Input"),
        ({"name": "x", "steps": [{"press": "Up", "speed": 2}]}, "step 1 (speed): Extra inputs"),
        ({"name": "x", "steps": [{"wait": -1}]}, "step 1 (wait): Input should be greater"),
        ({"name": "x", "version": 2, "steps": [{"wait": 1}]}, "version: Input should be 1"),
    ],
)
def test_validation_errors(data: object, message: str) -> None:
    with pytest.raises(SpecError) as excinfo:
        parse_spec(data, source="test.yaml")
    assert message in str(excinfo.value)
    assert str(excinfo.value).startswith("test.yaml:")


def test_reports_every_invalid_step(tmp_path: Path) -> None:
    path = write(tmp_path, "name: x\nsteps:\n  - press: Up\n  - wait: 0\n  - foo: 1\n")
    with pytest.raises(SpecError) as excinfo:
        load_spec(path)
    lines = str(excinfo.value).splitlines()
    assert lines[1].startswith("  - step 2 (wait)")
    assert lines[2].startswith("  - step 3:")


def test_invalid_yaml(tmp_path: Path) -> None:
    with pytest.raises(SpecError, match="invalid YAML"):
        load_spec(write(tmp_path, "name: [unclosed\n"))


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(SpecError, match="No such file"):
        load_spec(tmp_path / "missing.yaml")
