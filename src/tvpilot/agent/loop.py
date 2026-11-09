"""The vision agent: look at the screen, ask the model, press keys, repeat."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

from PIL import Image
from pydantic import BaseModel

from tvpilot.agent.actions import (
    ACTION_SCHEMA,
    VERDICT_SCHEMA,
    AgentAction,
    Verdict,
    parse_reply,
)
from tvpilot.agent.prompts import CHECK_SYSTEM, NAVIGATE_SYSTEM, check_prompt, navigate_prompt
from tvpilot.devices.base import TVDevice
from tvpilot.llm.base import LLMError, Usage, VisionModel
from tvpilot.video.frames import (
    CHANGE_THRESHOLD,
    FrameSource,
    difference,
    encode_jpeg,
    is_blank,
    signature,
    wait_for_stable,
)

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class AgentSettings:
    max_steps: int = 15
    key_delay: float = 0.4  # seconds between keys pressed in one turn
    # Max seconds to wait for the screen to stop changing. A Roku TV's menus settle within
    # about 2.5 s; playing video never does, so every turn on it waits this long.
    settle_timeout: float = 3.0
    settle_interval: float = 0.3
    settle_quiet: float = 0.6  # seconds without change before the screen counts as settled
    max_unchanged: int = 4  # give up after this many turns in a row with no visible change
    history_turns: int = 8  # previous turns included in each prompt
    max_tokens: int = 150_000  # token budget for one goal
    max_output_tokens: int = 2048
    image_width: int = 1024
    jpeg_quality: int = 75


@dataclass(frozen=True)
class AgentTurn:
    index: int
    screenshot: bytes
    observation: str
    reasoning: str
    action: str
    duration: float
    usage: Usage
    note: str = ""
    time: float = 0.0  # when the screenshot was taken, in seconds since the epoch (like logs)


@dataclass
class AgentResult:
    goal: str
    success: bool
    message: str
    turns: list[AgentTurn] = field(default_factory=list)

    @property
    def usage(self) -> Usage:
        return sum((turn.usage for turn in self.turns), Usage())


@dataclass
class _Navigation:
    """What the agent remembers between turns of one goal."""

    history: list[str] = field(default_factory=list)
    unchanged: int = 0  # consecutive turns where keys did not change the screen
    previous: Image.Image | None = None  # signature of the last screen acted on
    pressed_last: bool = False
    last_keys: tuple[str, ...] = ()  # the keys pressed in the last turn


class VisionAgent:
    def __init__(
        self,
        device: TVDevice,
        screen: FrameSource,
        model: VisionModel,
        *,
        settings: AgentSettings | None = None,
        on_turn: Callable[[AgentTurn], None] | None = None,
        should_stop: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,  # stamps turns, to line them up with logs
    ) -> None:
        self.device = device
        self.screen = screen
        self.model = model
        self.settings = settings or AgentSettings()
        self._on_turn = on_turn
        self._should_stop = should_stop
        self._sleep = sleep
        self._clock = clock
        self._wall_clock = wall_clock

    def achieve(self, goal: str, *, max_steps: int | None = None) -> AgentResult:
        """Navigate until the model reports the goal is visible, or a limit is hit."""
        limit = max_steps or self.settings.max_steps
        result = AgentResult(goal, success=False, message="")
        state = _Navigation()
        for index in range(1, limit + 1):
            outcome = self._turn(goal, index, limit, result, state)
            if outcome is not None:
                success, message = outcome
                return self._finish(result, success, message)
        return self._finish(result, False, f"goal not reached within {limit} turns")

    def _turn(
        self, goal: str, index: int, limit: int, result: AgentResult, state: "_Navigation"
    ) -> tuple[bool, str] | None:
        """One look-decide-act cycle. Returns ``(success, message)`` when navigation ends."""
        s = self.settings
        if self._should_stop():
            return False, "stopped"
        started = self._clock()
        frame = self._stable_frame(state.previous if state.pressed_last else None)
        seen_at = self._wall_clock()
        current = signature(frame)
        notes: list[str] = []
        if (
            state.pressed_last
            and state.previous is not None
            and difference(state.previous, current) < CHANGE_THRESHOLD
        ):
            state.unchanged += 1
            keys = ", ".join(state.last_keys)
            notes.append(
                f"The screen did not change after your last keys ({keys}). Pressing them again "
                "will not help: the focus may not be where you think. Find the highlighted item "
                "again, then choose different keys."
            )
            if state.unchanged >= s.max_unchanged:
                return False, f"the screen stopped changing for {state.unchanged} turns"
        else:
            state.unchanged = 0
        if is_blank(frame):
            notes.append("The screen is black: it may be loading, or the TV may be off.")

        image = encode_jpeg(frame, max_width=s.image_width, quality=s.jpeg_quality)
        prompt = navigate_prompt(goal, index, limit, state.history[-s.history_turns :], notes)
        try:
            action, usage = self._ask(NAVIGATE_SYSTEM, prompt, image, ACTION_SCHEMA, AgentAction)
        except LLMError as e:
            return False, f"model error: {e}"

        self._perform(action)
        self._add_turn(
            result,
            AgentTurn(
                index=index,
                screenshot=image,
                observation=action.observation,
                reasoning=action.reasoning,
                action=action.summary(),
                duration=self._clock() - started,
                usage=usage,
                note=" ".join(notes),
                time=seen_at,
            ),
        )
        if action.action in ("done", "fail"):
            done = action.action == "done"
            message = action.reasoning or action.observation
            return done, message if done else f"agent gave up: {action.reasoning}"
        if result.usage.total > s.max_tokens:
            return False, f"token budget of {s.max_tokens} exceeded"

        state.history.append(f"{index}. saw: {action.observation} | did: {action.summary()}")
        state.previous = current
        state.pressed_last = action.action == "press"
        state.last_keys = tuple(action.keys) if state.pressed_last else ()
        return None

    def _perform(self, action: AgentAction) -> None:
        if action.action == "wait":
            self._sleep(action.seconds)
        elif action.action == "press":
            for n, key in enumerate(action.keys):
                if n:
                    self._sleep(self.settings.key_delay)
                self.device.press(key)

    def check(self, statement: str) -> AgentResult:
        """Ask the model whether a statement about the current screen is true."""
        s = self.settings
        result = AgentResult(statement, success=False, message="")
        started = self._clock()
        image = encode_jpeg(self._stable_frame(), max_width=s.image_width, quality=s.jpeg_quality)
        seen_at = self._wall_clock()
        try:
            verdict, usage = self._ask(
                CHECK_SYSTEM, check_prompt(statement), image, VERDICT_SCHEMA, Verdict
            )
        except LLMError as e:
            return self._finish(result, False, f"model error: {e}")
        self._add_turn(
            result,
            AgentTurn(
                index=1,
                screenshot=image,
                observation=verdict.reason,
                reasoning="",
                action="pass" if verdict.passed else "fail",
                duration=self._clock() - started,
                usage=usage,
                time=seen_at,
            ),
        )
        return self._finish(result, verdict.passed, verdict.reason)

    def _stable_frame(self, before: Image.Image | None = None) -> Image.Image:
        """The screen once it stops changing; ``before`` is the signature it had before a key."""
        s = self.settings
        return wait_for_stable(
            self.screen,
            timeout=s.settle_timeout,
            interval=s.settle_interval,
            quiet=s.settle_quiet,
            changed_from=before,
            sleep=self._sleep,
            clock=self._clock,
        )

    def _ask(
        self, system: str, prompt: str, image: bytes, schema: dict[str, object], kind: type[T]
    ) -> tuple[T, Usage]:
        """Ask once; on an invalid reply, ask again with the error. Raises LLMError."""
        usage = Usage()
        error = ""
        for _ in range(2):
            completion = self.model.complete(
                system,
                prompt,
                [image],
                json_schema=schema,
                max_tokens=self.settings.max_output_tokens,
            )
            usage += completion.usage
            try:
                return parse_reply(completion.text, kind), usage
            except ValueError as e:
                error = str(e)
                prompt += (
                    f"\n\nYour previous reply was invalid ({error}). Reply again with JSON only."
                )
        raise LLMError(f"invalid reply twice: {error}")

    def _add_turn(self, result: AgentResult, turn: AgentTurn) -> None:
        result.turns.append(turn)
        if self._on_turn:
            self._on_turn(turn)

    @staticmethod
    def _finish(result: AgentResult, success: bool, message: str) -> AgentResult:
        result.success = success
        result.message = message
        return result
