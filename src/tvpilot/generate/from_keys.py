"""Build a spec straight from recorded key events, with no model involved."""

import math
from collections.abc import Sequence
from itertools import pairwise
from statistics import median
from typing import Any

from tvpilot.devices.keys import LITERAL_PREFIX
from tvpilot.record.recording import FrameRecord, KeyEvent
from tvpilot.spec.models import PressStep, Step, TestSpec, TypeStep, parse_spec

REPEAT_GAP = 1.0  # same-key presses closer together than this become one step with ``repeat``
RESPONSE_TIME = 0.5  # screen changes this soon after a key are the UI reacting, not loading
WAIT_MARGIN = 0.5  # extra time added after the last loading change
MIN_WAIT = 1.0  # shorter waits are dropped
MAX_WAIT = 30.0
PAUSE_WAIT = 2.0  # without frames: keep pauses at least this long ...
MAX_PAUSE_WAIT = 10.0  # ... capped, since long pauses were probably the person thinking
DEFAULT_INTERVAL = PressStep.model_fields["interval"].default


def spec_from_events(
    events: Sequence[KeyEvent], *, name: str, frames: Sequence[FrameRecord] = ()
) -> TestSpec:
    """Replay the keys exactly, with repeated keys grouped and typed text merged.

    With ``frames``, a pause becomes a ``wait`` only if the screen kept changing during it (an
    app or page loading), long enough to cover that change; pauses where the person was just
    looking are dropped. Without frames, every pause of ``PAUSE_WAIT`` seconds or more is kept.

    Raises:
        ValueError: if there are no events.
    """
    if not events:
        raise ValueError("the recording has no key presses")
    steps: list[dict[str, Any]] = []
    last_time: float | None = None
    i = 0
    while i < len(events):
        j = _group_end(events, i)
        if last_time is not None:
            wait = _wait_between(last_time, events[i].t, frames)
            if wait:
                steps.append({"wait": wait})
        steps.append(_step(events[i:j]))
        last_time = events[j - 1].t
        i = j
    return parse_spec({"name": name, "steps": steps}, source="recording")


def _wait_between(start: float, end: float, frames: Sequence[FrameRecord]) -> float | None:
    if frames:
        loading = [f.t for f in frames if start + RESPONSE_TIME < f.t < end]
        if not loading:
            return None
        wait = math.ceil((max(loading) - start + WAIT_MARGIN) * 2) / 2
        return min(wait, MAX_WAIT) if wait >= MIN_WAIT else None
    gap = end - start
    return min(round(gap * 2) / 2, MAX_PAUSE_WAIT) if gap >= PAUSE_WAIT else None


def _group_end(events: Sequence[KeyEvent], start: int) -> int:
    first = events[start].key
    end = start + 1
    if first.startswith(LITERAL_PREFIX):
        while end < len(events) and events[end].key.startswith(LITERAL_PREFIX):
            end += 1
    else:
        while (
            end < len(events)
            and events[end].key == first
            and events[end].t - events[end - 1].t < REPEAT_GAP
        ):
            end += 1
    return end


def _step(group: Sequence[KeyEvent]) -> dict[str, Any]:
    first = group[0].key
    if first.startswith(LITERAL_PREFIX):
        return {"type": "".join(event.key[len(LITERAL_PREFIX) :] for event in group)}
    step: dict[str, Any] = {"press": first}
    if len(group) > 1:
        step["repeat"] = len(group)
        gaps = [after.t - before.t for before, after in pairwise(group)]
        interval = max(0.1, round(median(gaps), 1))
        if interval != DEFAULT_INTERVAL:
            step["interval"] = interval
    return step


def step_keys(step: Step) -> list[str]:
    """The keys one step sends (none for steps other than ``press`` and ``type``)."""
    if isinstance(step, PressStep):
        return [step.press] * step.repeat
    if isinstance(step, TypeStep):
        return [LITERAL_PREFIX + char for char in step.type]
    return []


def key_sequence(spec: TestSpec) -> list[str]:
    """Every key the spec's ``press`` and ``type`` steps send, in order."""
    return [key for step in spec.steps for key in step_keys(step)]


def describe_keys(keys: Sequence[str]) -> str:
    """Compact form for prompts and messages: ``Down x3, Select, type 'hi'``."""
    parts: list[str] = []
    i = 0
    while i < len(keys):
        j = i + 1
        if keys[i].startswith(LITERAL_PREFIX):
            while j < len(keys) and keys[j].startswith(LITERAL_PREFIX):
                j += 1
            text = "".join(key[len(LITERAL_PREFIX) :] for key in keys[i:j])
            parts.append(f"type {text!r}")
        else:
            while j < len(keys) and keys[j] == keys[i]:
                j += 1
            parts.append(keys[i] + (f" x{j - i}" if j - i > 1 else ""))
        i = j
    return ", ".join(parts)
