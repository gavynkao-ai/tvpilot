"""Test spec schema and YAML loading.

A spec is a named list of steps. Each step is a mapping with exactly one *action* key, plus
optional settings for that action::

    name: Launch an app
    steps:
      - press: Home
      - press: Down
        repeat: 2
      - launch: TubeView
      - wait: 1.5
      - assert_app: TubeView
      - goal: Open Settings > Display > Picture mode   # vision agent
      - assert_screen: Picture mode options are listed  # vision check
      - assert_playing: true   # video is moving (watches the screen; no model)
      - scan_menus: Tubi       # remember the app's menu items (vision)
      - goto: Live Right Now   # walk to a remembered menu item, checking each key (vision)
        app: Tubi

Every ``press``, ``type`` and ``launch`` is checked after it ran (see ``Runner``). These steps
can also say what should happen::

      - press: Right
        expect_change: true    # fails if the screen looks the same (no model)
      - press: Select
        expect: The Settings menu is open   # vision check, also for launch, type and wait

A spec can also fail on debug log lines (``tvpilot run --log ...``)::

    fail_on_log: ["Kernel panic", "FATAL"]   # regular expressions
"""

import re
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationError,
    field_validator,
)
from pydantic_core import ErrorDetails

from tvpilot.devices.keys import normalize_key


class SpecError(Exception):
    """A spec file could not be read or failed validation."""


class _Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: ClassVar[str]
    name: str | None = Field(default=None, description="Optional label shown in reports.")

    def label(self) -> str:
        return self.name or self.describe()

    def describe(self) -> str:
        raise NotImplementedError


class _CheckedStep(_Step):
    """A step that can say what the screen should show afterwards."""

    expect: str | None = Field(
        default=None,
        min_length=1,
        description="Checked on the screen after the step by the vision model.",
    )


class _KeyStep(_CheckedStep):
    expect_change: bool | None = Field(
        default=None,
        description="Fail unless the screen changed (true) or stayed the same (false).",
    )


class PressStep(_KeyStep):
    """Press a remote key, optionally several times."""

    action: ClassVar[str] = "press"
    press: str
    repeat: int = Field(default=1, ge=1, le=100)
    interval: float = Field(default=0.3, ge=0, description="Seconds between repeated presses.")

    @field_validator("press")
    @classmethod
    def _known_key(cls, value: str) -> str:
        return normalize_key(value)

    def describe(self) -> str:
        return f"press {self.press}" + (f" x{self.repeat}" if self.repeat > 1 else "")


class WaitStep(_CheckedStep):
    """Pause for a number of seconds."""

    action: ClassVar[str] = "wait"
    wait: float = Field(gt=0, le=3600)

    def describe(self) -> str:
        return f"wait {self.wait:g}s"


class LaunchStep(_CheckedStep):
    """Launch an app by ID or (partial) name."""

    action: ClassVar[str] = "launch"
    launch: str = Field(min_length=1)

    def describe(self) -> str:
        return f"launch {self.launch}"


class TypeStep(_KeyStep):
    """Type text into the focused on-screen keyboard."""

    action: ClassVar[str] = "type"
    type: str = Field(min_length=1)

    def describe(self) -> str:
        return f"type {self.type!r}"


class AssertAppStep(_Step):
    """Check which app is in the foreground, by ID or name ("home" for the home screen)."""

    action: ClassVar[str] = "assert_app"
    assert_app: str = Field(min_length=1)
    timeout: float = Field(
        default=5.0,
        ge=0,
        le=120,
        description="Seconds to keep checking: a TV switches apps a moment after the key.",
    )

    def describe(self) -> str:
        return f"assert app is {self.assert_app}"


class GoalStep(_Step):
    """Let the vision agent navigate until the goal is visible on screen."""

    action: ClassVar[str] = "goal"
    goal: str = Field(min_length=1)
    max_steps: int = Field(default=15, ge=1, le=100, description="Max agent turns.")

    def describe(self) -> str:
        return f"goal: {self.goal}"


class AssertScreenStep(_Step):
    """Ask the vision model whether a statement about the current screen is true."""

    action: ClassVar[str] = "assert_screen"
    assert_screen: str = Field(min_length=1)

    def describe(self) -> str:
        return f"assert screen: {self.assert_screen}"


class AssertPlayingStep(_Step):
    """Check whether video is playing by watching the screen for motion (no model needed)."""

    action: ClassVar[str] = "assert_playing"
    assert_playing: bool = Field(description="true: video is playing; false: paused or frozen.")
    seconds: float = Field(default=3.0, ge=1, le=30, description="How long to watch the screen.")

    def describe(self) -> str:
        return "assert video is " + ("playing" if self.assert_playing else "paused or still")


class ScanMenusStep(_Step):
    """Open an app and remember the items of its menus along the top and the left."""

    action: ClassVar[str] = "scan_menus"
    scan_menus: str = Field(min_length=1, max_length=100, description="The app, by name or ID.")

    def describe(self) -> str:
        return f"scan the menus of {self.scan_menus}"


class GotoStep(_Step):
    """Walk the focus to a remembered menu item, checking the screen after every key, and open
    it. The app's menus are scanned first if they are not remembered yet."""

    action: ClassVar[str] = "goto"
    goto: str = Field(min_length=1, max_length=80, description="The menu item's name.")
    app: str | None = Field(
        default=None,
        max_length=100,
        description="Opened first unless it is in front; default: the app in front.",
    )
    select: bool = Field(default=True, description="Press Select on it and check it opened.")

    def describe(self) -> str:
        return f"go to {self.goto}" + (f" in {self.app}" if self.app else "")


STEP_TYPES: tuple[type[_Step], ...] = (
    PressStep,
    WaitStep,
    LaunchStep,
    TypeStep,
    AssertAppStep,
    GoalStep,
    AssertScreenStep,
    AssertPlayingStep,
    ScanMenusStep,
    GotoStep,
)
VISION_STEP_TYPES = (GoalStep, AssertScreenStep, ScanMenusStep, GotoStep)
ACTIONS = tuple(step.action for step in STEP_TYPES)


def _step_action(value: Any) -> str | None:
    if isinstance(value, _Step):
        return value.action
    if isinstance(value, dict):
        found = [action for action in ACTIONS if action in value]
        if len(found) == 1:
            return found[0]
    return None


Step = Annotated[
    Annotated[PressStep, Tag("press")]
    | Annotated[WaitStep, Tag("wait")]
    | Annotated[LaunchStep, Tag("launch")]
    | Annotated[TypeStep, Tag("type")]
    | Annotated[AssertAppStep, Tag("assert_app")]
    | Annotated[GoalStep, Tag("goal")]
    | Annotated[AssertScreenStep, Tag("assert_screen")]
    | Annotated[AssertPlayingStep, Tag("assert_playing")]
    | Annotated[ScanMenusStep, Tag("scan_menus")]
    | Annotated[GotoStep, Tag("goto")],
    Discriminator(
        _step_action,
        custom_error_type="invalid_step",
        custom_error_message=f"a step needs exactly one action: {', '.join(ACTIONS)}",
    ),
]


class TestSpec(BaseModel):
    """A named, ordered list of steps."""

    __test__: ClassVar[bool] = False  # not a pytest test class

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    name: str = Field(min_length=1)
    description: str = ""
    steps: list[Step] = Field(min_length=1)
    fail_on_log: list[str] = Field(
        default_factory=list,
        description="Regular expressions; a step fails if a log line matches one of them.",
    )

    @field_validator("fail_on_log")
    @classmethod
    def _valid_patterns(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            if not pattern:
                raise ValueError("log patterns cannot be empty")
            try:
                re.compile(pattern)
            except re.error as e:
                raise ValueError(f"invalid regular expression {pattern!r}: {e}") from e
        return patterns

    @property
    def needs_vision(self) -> bool:
        """Whether any step needs a vision model and a screen source."""
        return any(
            isinstance(step, VISION_STEP_TYPES)
            or (isinstance(step, _CheckedStep) and step.expect is not None)
            for step in self.steps
        )


def load_spec(path: Path) -> TestSpec:
    """Read and validate a YAML spec file.

    Raises:
        SpecError: with a readable, step-numbered message.
    """
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise SpecError(f"{path}: {e.strerror}") from e
    except yaml.YAMLError as e:
        raise SpecError(f"{path}: invalid YAML: {e}") from e
    return parse_spec(data, source=str(path))


def parse_spec(data: Any, *, source: str = "spec") -> TestSpec:
    if not isinstance(data, dict):
        raise SpecError(f"{source}: expected a mapping with 'name' and 'steps'")
    try:
        return TestSpec.model_validate(data)
    except ValidationError as e:
        problems = "\n".join(f"  - {_format_error(error)}" for error in e.errors())
        raise SpecError(f"{source}: invalid spec\n{problems}") from e


def _format_error(error: ErrorDetails) -> str:
    match error["loc"]:
        case ("steps", int(index), *rest):
            where = f"step {index + 1}"
            path = [str(part) for part in rest]
            if path and path[0] in ACTIONS:  # drop the union tag pydantic adds
                path = path[1:]
            if path:
                where += f" ({'.'.join(path)})"
        case loc:
            where = ".".join(str(part) for part in loc) or "spec"
    return f"{where}: {error['msg']}"
