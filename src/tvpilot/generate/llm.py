"""Use a model to write test specs from recordings, and to edit specs from instructions."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from tvpilot.generate.from_keys import (
    describe_keys,
    key_sequence,
    spec_from_events,
    step_keys,
)
from tvpilot.llm.base import LLMError, Usage, VisionModel
from tvpilot.llm.jsonutil import extract_json_object
from tvpilot.record.keyframes import select_keyframes
from tvpilot.record.recording import Recording
from tvpilot.spec.dump import dump_spec, step_to_dict
from tvpilot.spec.models import SpecError, Step, TestSpec, WaitStep, parse_spec
from tvpilot.video.frames import encode_jpeg

Style = Literal["exact", "goals"]

MAX_OUTPUT_TOKENS = 8192
KEYFRAME_WIDTH = 768

STEP_FORMS = """\
Spec JSON: {"name": str, "description": str, "steps": [step, ...]}, and optionally
"fail_on_log": [regular expression, ...]: a step fails when a debug log line that came while it ran
matches one (only when asked to check the log; it needs an open log). Each step is an object with
exactly one action key, plus optional "name" (a short label):
  {"press": KEY}                      remote key; optional "repeat": int, "interval": seconds
  {"wait": seconds}
  {"type": "text"}                    on-screen keyboard text
  {"launch": "app name or id"}
  {"assert_app": "app name or id"}    the app in the foreground ("home" for the home screen)
  {"goal": "what to achieve"}         a vision agent navigates; optional "max_steps": int
  {"assert_screen": "statement"}      a vision model checks the statement against the screen
  {"assert_playing": true|false}      video is playing (true) or paused/frozen (false), judged by
                                      watching the screen for motion; optional "seconds"
  {"scan_menus": "app"}               open the app and remember its menu items (tabs along the
                                      top, a menu along the left)
  {"goto": "menu item"}               walk to a menu item of an app and open it, checking every
                                      key on the screen; optional "app" (opened first)
press, type, launch and wait also take an optional "expect": "statement", checked by a vision
model right after the step; press and type take an optional "expect_change": true|false, which
fails the step unless the screen changed (true) or stayed the same (false). Every launch and
Home press is checked anyway: use these options only when asked to, or to keep existing ones.
KEY is one of: Home, Back, Select, Up, Down, Left, Right, Play, Rev, Fwd, InstantReplay, Info,
Search, Enter, Backspace, VolumeUp, VolumeDown, VolumeMute. Play toggles between playing and
paused: pressing it while video plays pauses it."""

GENERATE_SYSTEM = f"""\
You turn a recording of someone operating a TV into an automated test spec.

You receive keyframes (screenshots in time order) and, when available, the exact remote keys \
that were pressed with their times.

{STEP_FORMS}

Rules for assert_screen checkpoints: add one after each meaningful milestone (a new screen \
opened, a setting changed, playback started). Make each one specific and checkable from a \
single screenshot: name the visible screen, menu path, focused item, or value, using the exact \
text shown on screen. Only describe screens that have settled: never a loading screen, a \
spinner, or an animation, because the check runs after the screen stops changing. Do not add a \
checkpoint for every key.

Name the spec after what the user accomplished. Reply with a single JSON object only."""

STYLE_RULES: dict[Style, str] = {
    "exact": (
        "Style: exact. The press and type steps must reproduce the recorded keys exactly, in "
        "order, with nothing added or removed. Group identical consecutive keys with 'repeat'. "
        "Leave out wait steps: the measured waits are added for you after the keys that cause "
        "loading. Give press steps short names saying what they do, and add "
        "assert_screen checkpoints between them."
    ),
    "goals": (
        "Style: goals. Describe what the user did as goal steps, one per sub-task (for example "
        "'Open Settings > Display > Picture mode and select Movie'), each followed by an "
        "assert_screen checkpoint. Do not list individual keys."
    ),
}

EDIT_SYSTEM = f"""\
You edit automated TV test specs. You receive the current spec as YAML and an instruction. \
Apply the instruction and change nothing else.

{STEP_FORMS}

Reply with the complete updated spec as a single JSON object only."""


def _step_variant(action: str, kind: str, **options: str) -> dict[str, Any]:
    properties = {action: {"type": kind}, **{key: {"type": t} for key, t in options.items()}}
    return {
        "type": "object",
        "properties": {**properties, "name": {"type": "string"}},
        "required": [action],
    }


_KEY_CHECKS = {"expect": "string", "expect_change": "boolean"}

# One variant per step type: with a single object listing every field, schema-constrained
# models fill in fields of other step types (a "max_steps" on a press, a second action).
_STEP_SCHEMA: dict[str, Any] = {
    "anyOf": [
        _step_variant("press", "string", repeat="integer", interval="number", **_KEY_CHECKS),
        _step_variant("wait", "number", expect="string"),
        _step_variant("type", "string", **_KEY_CHECKS),
        _step_variant("launch", "string", expect="string"),
        _step_variant("assert_app", "string", timeout="number"),
        _step_variant("goal", "string", max_steps="integer"),
        _step_variant("assert_screen", "string"),
        _step_variant("assert_playing", "boolean", seconds="number"),
        _step_variant("scan_menus", "string"),
        _step_variant("goto", "string", app="string", select="boolean"),
    ]
}
SPEC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "steps": {"type": "array", "items": _STEP_SCHEMA},
        "fail_on_log": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "steps"],
}


class GenerationError(Exception):
    """The model did not produce a usable spec."""


@dataclass(frozen=True)
class Generated:
    spec: TestSpec
    usage: Usage
    note: str = ""  # set when the result is a fallback rather than what the model wrote


def generate_spec(
    recording: Recording,
    model: VisionModel,
    *,
    style: Style | None = None,
    name: str | None = None,
    max_frames: int = 20,
) -> Generated:
    """Write a spec for a recording.

    ``exact`` (the default when keys were recorded) keeps the recorded keys and adds named steps
    and checkpoints; the model's output is rejected unless it sends exactly the recorded keys,
    and after two rejections the key-exact spec is returned without checkpoints. ``goals``
    (the default for videos) describes the session as vision-agent goals.

    Raises:
        GenerationError: if no spec can be produced.
    """
    keys = [event.key for event in recording.events]
    style = style or ("exact" if keys else "goals")
    if style == "exact" and not keys:
        raise GenerationError("the 'exact' style needs recorded keys; use the 'goals' style")
    frames = select_keyframes(recording.frames, max_frames=max_frames)
    if style == "goals" and not frames:
        raise GenerationError("the 'goals' style needs screen frames, and this recording has none")

    images = [
        encode_jpeg(recording.load_image(frame), max_width=KEYFRAME_WIDTH, quality=70)
        for frame in frames
    ]
    prompt = _generation_prompt(recording, [frame.t for frame in frames], style, name)

    def check(spec: TestSpec) -> None:
        if style == "exact":
            _check_keys(spec, keys)

    fallback_name = name or f"Recorded: {recording.name}"
    try:
        generated = _ask_for_spec(model, GENERATE_SYSTEM, prompt, images, check)
    except _RejectedError as e:
        if style != "exact":
            raise
        return Generated(
            spec_from_events(recording.events, name=fallback_name, frames=recording.frames),
            e.usage,
            note=f"used the recorded keys without AI checkpoints ({e})",
        )
    if style == "exact":
        draft = spec_from_events(recording.events, name="draft", frames=recording.frames)
        generated = Generated(apply_waits(generated.spec, draft), generated.usage)
    return generated


def apply_waits(spec: TestSpec, draft: TestSpec) -> TestSpec:
    """Put the measured waits of ``draft`` into ``spec`` (whose keys match the draft).

    The model's own waits are dropped. Each measured wait goes right after the step that sends
    the key it follows, so any checkpoint the model placed after that step runs once the screen
    has finished loading, not during it.
    """
    waits: dict[int, float] = {}
    sent = 0
    for step in draft.steps:
        if isinstance(step, WaitStep):
            waits[sent] = step.wait
        else:
            sent += len(step_keys(step))
    steps: list[Step] = []
    sent = 0
    for step in spec.steps:
        if isinstance(step, WaitStep):
            continue
        steps.append(step)
        keys = len(step_keys(step))
        if keys:
            due = [waits[k] for k in range(sent + 1, sent + keys + 1) if k in waits]
            sent += keys
            if due:
                steps.append(WaitStep(wait=max(due)))
    return spec.model_copy(update={"steps": steps})


def edit_spec(spec: TestSpec, instruction: str, model: VisionModel) -> Generated:
    """Apply a natural-language change to a spec. Raises GenerationError."""
    prompt = f"Current spec:\n```yaml\n{dump_spec(spec)}```\n\nInstruction: {instruction}"
    return _ask_for_spec(model, EDIT_SYSTEM, prompt, [], lambda _: None)


class _RejectedError(GenerationError):
    def __init__(self, message: str, usage: Usage) -> None:
        super().__init__(message)
        self.usage = usage


def _ask_for_spec(
    model: VisionModel,
    system: str,
    prompt: str,
    images: Sequence[bytes],
    check: Callable[[TestSpec], None],
) -> Generated:
    usage = Usage()
    feedback = error = ""
    for _ in range(2):
        try:
            completion = model.complete(
                system,
                prompt + feedback,
                images,
                json_schema=SPEC_SCHEMA,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
        except LLMError as e:
            raise _RejectedError(f"model error: {e}", usage) from e
        usage += completion.usage
        try:
            spec = _parse(completion.text)
            check(spec)
        except (ValueError, SpecError) as e:
            error = str(e)
            feedback = (
                f"\n\nYour previous answer was rejected:\n{error}\n"
                "Reply again with the corrected JSON object only."
            )
            continue
        return Generated(spec, usage)
    raise _RejectedError(f"the model's spec was rejected twice: {error}", usage)


def _parse(text: str) -> TestSpec:
    return spec_from_model(json.loads(extract_json_object(text)))


def spec_from_model(data: Any) -> TestSpec:
    """Validate a spec a model produced as JSON. Raises SpecError."""
    if isinstance(data, dict) and isinstance(data.get("steps"), list):
        # Schema-constrained models sometimes fill unused optional fields with null.
        data = {
            **{key: value for key, value in data.items() if value is not None},
            "steps": [
                {key: value for key, value in step.items() if value is not None}
                if isinstance(step, dict)
                else step
                for step in data["steps"]
            ],
        }
    return parse_spec(data, source="model output")


def _check_keys(spec: TestSpec, recorded: Sequence[str]) -> None:
    produced = key_sequence(spec)
    if produced == list(recorded):
        return
    position = next(
        (i for i, (a, b) in enumerate(zip(produced, recorded, strict=False)) if a != b),
        min(len(produced), len(recorded)),
    )
    raise ValueError(
        "the press and type steps must send exactly the recorded keys. "
        f"Recorded: {describe_keys(recorded)}. Yours: {describe_keys(produced)}. "
        f"First difference at key #{position + 1}."
    )


def _generation_prompt(
    recording: Recording, frame_times: Sequence[float], style: Style, name: str | None
) -> str:
    lines = [f"Recording: {recording.duration:.1f}s from {recording.meta.source or 'a TV'}."]
    if frame_times:
        times = ", ".join(f"image {i} at {t:.1f}s" for i, t in enumerate(frame_times, 1))
        lines.append(f"Keyframes, in order: {times}.")
    if recording.events:
        lines.append("Recorded remote keys (seconds: key):")
        lines.extend(f"  {event.t:.1f}: {event.key}" for event in recording.events)
        if style == "exact":
            exact = spec_from_events(recording.events, name="draft", frames=recording.frames)
            lines.append(
                "The same keys grouped into steps (waits shown for context only):\n"
                + json.dumps([step_to_dict(step) for step in exact.steps])
            )
    else:
        lines.append("No key log: infer what the user did from the keyframes.")
    lines.append(STYLE_RULES[style])
    if name:
        lines.append(f"Use this spec name: {name}")
    return "\n".join(lines)
