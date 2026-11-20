"""What the model may answer, and how replies are parsed and validated."""

from collections.abc import Sequence
from typing import Any, Literal, Self, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from tvpilot.devices.keys import normalize_key
from tvpilot.llm.jsonutil import extract_json_object

MAX_KEYS_PER_TURN = 5
MAX_WAIT_SECONDS = 10.0

# Keys the agent may press. Power and input switching are left out on purpose: turning the TV
# off or switching away from the device under test cannot be undone by looking at the screen.
AGENT_KEYS: tuple[str, ...] = (
    "Home",
    "Back",
    "Select",
    "Up",
    "Down",
    "Left",
    "Right",
    "Play",
    "Rev",
    "Fwd",
    "InstantReplay",
    "Info",
    "Search",
    "Backspace",
    "VolumeUp",
    "VolumeDown",
    "VolumeMute",
)


class AgentAction(BaseModel):
    """One decision of the vision agent."""

    model_config = ConfigDict(extra="ignore")

    # The schema asks for both, but small local models behind servers that ignore the schema
    # often answer with the action alone. They only explain the action, so an answer without
    # them is still usable; the action and keys are what get checked.
    observation: str = ""
    reasoning: str = ""
    action: Literal["press", "wait", "launch", "done", "fail"]
    keys: list[str] = []
    seconds: float = 0.0
    app: str = ""  # with "launch": the app's name, from the list in the prompt

    @model_validator(mode="after")
    def _check_arguments(self) -> Self:
        if self.action == "press":
            if not self.keys:
                raise ValueError(f"'press' needs 1 to {MAX_KEYS_PER_TURN} keys")
            keys = [normalize_key(key) for key in self.keys]
            not_allowed = [key for key in keys if key not in AGENT_KEYS]
            if not_allowed:
                raise ValueError(f"keys not allowed: {', '.join(not_allowed)}")
            # Models asked for at most 5 keys still send 6 or 7 to walk a long list. Pressing
            # the first ones is safe: the next turn looks at the screen before going on.
            self.keys = keys[:MAX_KEYS_PER_TURN]
        elif self.action == "wait" and not 0 < self.seconds <= MAX_WAIT_SECONDS:
            raise ValueError(f"'wait' needs seconds between 0 and {MAX_WAIT_SECONDS:g}")
        elif self.action == "fail" and not (self.reasoning.strip() or self.observation.strip()):
            # Small models give up on a splash screen without a word: make them say why.
            raise ValueError(
                "'fail' needs the reason in \"reasoning\"; if the screen is loading or shows "
                'an app\'s logo, answer "wait" instead'
            )
        elif self.action == "launch":
            self.app = " ".join(self.app.split())
            if not self.app:
                raise ValueError("'launch' needs the app's name in \"app\"")
        return self

    def summary(self) -> str:
        if self.action == "press":
            return "press " + ", ".join(self.keys)
        if self.action == "wait":
            return f"wait {self.seconds:g}s"
        if self.action == "launch":
            return f"launch {self.app}"
        return self.action


class Verdict(BaseModel):
    """The answer to a screen assertion."""

    model_config = ConfigDict(extra="ignore")

    passed: bool
    reason: str = ""  # asked for, but optional for the same reason as AgentAction's text


ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "observation": {"type": "string"},
        "reasoning": {"type": "string"},
        "action": {"type": "string", "enum": ["press", "wait", "done", "fail"]},
        "keys": {
            "type": "array",
            "items": {"type": "string", "enum": list(AGENT_KEYS)},
            "maxItems": MAX_KEYS_PER_TURN,
        },
        "seconds": {"type": "number"},
    },
    "required": ["observation", "reasoning", "action"],
}


def action_schema(apps: Sequence[str] = ()) -> dict[str, Any]:
    """The action schema; with the TV's app names, "launch" opens one of them directly."""
    if not apps:
        return ACTION_SCHEMA
    properties = dict(ACTION_SCHEMA["properties"])
    properties["action"] = {"type": "string", "enum": ["press", "wait", "launch", "done", "fail"]}
    properties["app"] = {"type": "string", "enum": list(apps)}
    return {**ACTION_SCHEMA, "properties": properties}


VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"passed": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["passed", "reason"],
}

T = TypeVar("T", bound=BaseModel)


def parse_reply(text: str, model: type[T]) -> T:
    """Parse a JSON reply, tolerating Markdown code fences and surrounding prose.

    Raises:
        ValueError: with a short description of what is wrong.
    """
    try:
        return model.model_validate_json(extract_json_object(text))
    except ValidationError as e:
        first = e.errors()[0]
        message = first["msg"].removeprefix("Value error, ")
        where = ".".join(str(part) for part in first["loc"])
        raise ValueError(f"{where}: {message}" if where else message) from e
