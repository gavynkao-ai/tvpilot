"""The vision agent: look at the screen, ask the model, press keys, repeat."""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TypeVar

from PIL import Image
from pydantic import BaseModel

from tvpilot.agent.actions import (
    VERDICT_SCHEMA,
    AgentAction,
    Verdict,
    action_schema,
    parse_reply,
)
from tvpilot.agent.prompts import CHECK_SYSTEM, check_prompt, navigate_prompt, navigate_system
from tvpilot.devices.base import App, DeviceError, PlaybackDevice, TVDevice, resolve_app
from tvpilot.llm.base import LLMError, Usage, VisionModel
from tvpilot.menus.store import MenuError, MenuStore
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

# A screen counts as one seen before when at most this fraction of its signature differs. Through
# a camera the same menu comes back at 0.00; neighbouring pages of a menu differ by 0.1 or more.
REVISIT_THRESHOLD = 0.02
# Keys pressed or apps launched before "fail" is taken at its word. Small models answer "fail"
# on the first screen that does not show the goal yet, before trying anything.
TRIES_BEFORE_FAIL = 3
# The same action this many turns in a row: scrolling a long row instead of using the menu.
SAME_IN_A_ROW = 4
# A goal about live video ("play a live channel", "播放Live節目", "直播"): the TV can tell.
LIVE = re.compile(r"(?<![a-z])live(?![a-z])|直播", re.IGNORECASE)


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
    # The screens acted on: (turn, signature, what was done there). A screen that comes back
    # tells the model that what it did there went in a circle.
    seen: list[tuple[int, Image.Image, str]] = field(default_factory=list)
    apps: list[App] = field(default_factory=list)  # the TV's apps, for the launch action
    tries: int = 0  # turns that pressed keys or launched an app
    known: str = ""  # the remembered menus of the apps the goal names


def named_apps(goal: str, apps: Sequence[App]) -> list[App]:
    """The apps a goal names ("play a live channel in Tubi" names "Tubi - Free Movies & TV").
    Only these may be launched: given every app, a model asked to "play a live channel" opens
    whichever app sounds live, not the one the user meant."""
    text = " ".join(goal.casefold().split())
    named = []
    for app in apps:
        short = re.split(r"\s+[-:|(]\s*|:\s*", app.name.casefold(), maxsplit=1)[0].strip()
        # Not inside a longer Latin word or number; Chinese text around it is fine ("在Tubi播放").
        if short and re.search(rf"(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])", text):
            named.append(app)
    return named


def _repeats(
    state: _Navigation, current: Image.Image, notes: list[str]
) -> tuple[list[tuple[int, str]], set[str]]:
    """Notes about repeating oneself: the screen of an earlier turn again (what was done there
    went in a circle), or the same key many turns in a row. Returns the earlier turns showing
    this screen, and the actions to send back if the model answers them again."""
    circled = [
        (turn, done)
        for turn, seen, done in state.seen[:-1]
        if difference(seen, current) <= REVISIT_THRESHOLD
    ]
    if circled:
        turns = ", ".join(str(turn) for turn, _ in circled)
        tried = "; ".join(dict.fromkeys(done for _, done in circled))
        notes.append(
            f"This is the same screen as at turn {turns}, where you did: {tried}. That led "
            "back here, so it goes in a circle: do something different now (for example "
            "move the focus Down, Left, or Right to another part of this screen"
            + (", or launch the app directly" if state.apps else "")
            + ")."
        )
    avoid = {done for _, done in circled}
    recent = [done for _, _, done in state.seen[-SAME_IN_A_ROW:]]
    if len(recent) == SAME_IN_A_ROW and len(set(recent)) == 1 and recent[0].startswith("press"):
        notes.append(
            f"You did {recent[0]!r} {SAME_IN_A_ROW} times in a row. If what you need is not "
            "in this row or list, stop scrolling it: look for a menu, a tab, or a category "
            "(usually along the top or the left edge) that leads to it."
        )
        avoid.add(recent[0])
    return circled, avoid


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
        menus: MenuStore | None = None,  # remembered app menus, shown to the model as a map
        new_logs: Callable[[], str] = str,  # the debug log since the last call, in short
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
        self.menus = menus
        self._new_logs = new_logs

    def achieve(self, goal: str, *, max_steps: int | None = None) -> AgentResult:
        """Navigate until the model reports the goal is visible, or a limit is hit."""
        limit = max_steps or self.settings.max_steps
        result = AgentResult(goal, success=False, message="")
        state = _Navigation(apps=named_apps(goal, self._apps()))
        state.known = self._known_menus(state.apps)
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
        frame = self.stable_frame(state.previous if state.pressed_last else None)
        seen_at = self._wall_clock()
        current = signature(frame)
        notes: list[str] = [state.known] if state.known else []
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
        circled, avoid = _repeats(state, current, notes)

        image = encode_jpeg(frame, max_width=s.image_width, quality=s.jpeg_quality)
        prompt = navigate_prompt(
            goal, index, limit, state.history[-s.history_turns :], notes, log=self._new_logs()
        )
        try:
            action, usage = self._decide(prompt, image, state, avoid)
        except LLMError as e:
            return False, f"model error: {e}"
        self._perform(action, state.apps)
        # "done" for a goal the TV itself can confirm (a live stream playing) is checked first.
        refused = self._refuse_done(goal) if action.action == "done" else ""
        if refused:
            notes.append(f"Not done: {refused}")
        self.report_turn(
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
        if action.action == "fail" or (action.action == "done" and not refused):
            done = action.action == "done"
            message = action.reasoning or action.observation
            return done, message if done else f"agent gave up: {action.reasoning}"
        if result.usage.total > s.max_tokens:
            return False, f"token budget of {s.max_tokens} exceeded"

        saw = f"saw: {action.observation} | " if action.observation else ""
        again = f" (the screen of turn {circled[0][0]} again)" if circled else ""
        if refused:
            again += f", but that was wrong: {refused}"
        state.history.append(f"{index}. {saw}did: {action.summary()}{again}")
        state.seen.append((index, current, action.summary()))
        state.previous = current
        state.pressed_last = action.action in ("press", "launch")
        state.tries += state.pressed_last
        state.last_keys = tuple(action.keys) if action.action == "press" else (action.summary(),)
        return None

    def _refuse_done(self, goal: str) -> str:
        """Why "done" is wrong, when the TV can tell: a goal about live video, and the TV
        reports nothing playing or an on-demand stream. Empty when it cannot tell."""
        if not LIVE.search(goal) or not isinstance(self.device, PlaybackDevice):
            return ""
        try:
            playback = self.device.playback()
        except (DeviceError, OSError):
            return ""
        if playback.state not in ("play", "buffer"):
            return f"the TV reports that nothing is playing (player state {playback.state!r})."
        if playback.live is False:
            return (
                "the TV reports that the video playing now is not live: it is an on-demand "
                "title. The goal needs a live channel; look for a Live or Live TV section."
            )
        return ""

    def _known_menus(self, apps: Sequence[App]) -> str:
        """A map of the menus remembered for these apps (see ``tvpilot.menus``), or ``""``."""
        if self.menus is None:
            return ""
        found = []
        for app in apps:
            try:
                menus = self.menus.get(app.id)
            except MenuError:  # an ID that cannot be a file name, or a damaged file
                continue
            if menus is not None and menus.menus:  # none: scanned, but it had no menus
                found.append(menus.describe())
        if not found:
            return ""
        return (
            "Menus remembered from a scan (names and order; the focus may start anywhere): "
            + " | ".join(found)
        )

    def _apps(self) -> list[App]:
        """The TV's apps, or none when the device cannot list them (then no launch action)."""
        try:
            return list(self.device.apps())
        except (DeviceError, OSError):
            return []

    def _decide(
        self, prompt: str, image: bytes, state: "_Navigation", avoid: set[str]
    ) -> tuple[AgentAction, Usage]:
        """The model's next action. One in ``avoid`` (it went in a circle on this screen, or
        was done many times in a row) is sent back once; small models answer the same again."""
        names = [app.name for app in state.apps]
        system = navigate_system(names)
        schema = action_schema(names)

        def check(action: AgentAction) -> None:
            if action.action == "launch":
                try:
                    action.app = resolve_app(action.app, state.apps).name
                except DeviceError as e:
                    raise ValueError(f"{e}; launch one of: {', '.join(names)}") from e

        action, usage = self.ask(system, prompt, image, schema, AgentAction, check=check)
        again = ""
        if action.action in ("press", "launch") and action.summary() in avoid:
            again = (
                f"You answered {action.summary()!r} again, but doing that has not reached the "
                "goal (it went in a circle, or kept scrolling the same row). Choose a different "
                "action."
            )
        elif action.action == "fail" and state.tries < TRIES_BEFORE_FAIL:
            again = (
                "You answered 'fail', but you have hardly tried yet. 'fail' means the goal cannot "
                "be reached at all, not that it is not on this screen yet. Navigate toward it: "
                "an app's menu is usually at the left or the top (try Back, Left, or Up)."
            )
        if again:
            prompt += f"\n\n{again}"
            action, more = self.ask(system, prompt, image, schema, AgentAction, check=check)
            usage += more
        return action, usage

    def _perform(self, action: AgentAction, apps: list[App]) -> None:
        if action.action == "launch":
            self.device.launch(resolve_app(action.app, apps).id)
        elif action.action == "wait":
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
        image = encode_jpeg(self.stable_frame(), max_width=s.image_width, quality=s.jpeg_quality)
        seen_at = self._wall_clock()
        try:
            verdict, usage = self.ask(
                CHECK_SYSTEM, check_prompt(statement), image, VERDICT_SCHEMA, Verdict
            )
        except LLMError as e:
            return self._finish(result, False, f"model error: {e}")
        self.report_turn(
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

    def stable_frame(self, before: Image.Image | None = None) -> Image.Image:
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

    def ask(
        self,
        system: str,
        prompt: str,
        image: bytes | Sequence[bytes],
        schema: dict[str, object],
        kind: type[T],
        *,
        check: Callable[[T], None] | None = None,
    ) -> tuple[T, Usage]:
        """Ask once about one image (or several); on an invalid reply (bad JSON, or ``check``
        raised ValueError), ask again with the error. Raises LLMError."""
        images = [image] if isinstance(image, bytes) else list(image)
        usage = Usage()
        error = ""
        for _ in range(2):
            completion = self.model.complete(
                system,
                prompt,
                images,
                json_schema=schema,
                max_tokens=self.settings.max_output_tokens,
            )
            usage += completion.usage
            try:
                reply = parse_reply(completion.text, kind)
                if check is not None:
                    check(reply)
                return reply, usage
            except ValueError as e:
                error = str(e)
                prompt += (
                    f"\n\nYour previous reply was invalid ({error}). Reply again with JSON only."
                )
        raise LLMError(f"invalid reply twice: {error}")

    def sleep(self, seconds: float) -> None:
        self._sleep(seconds)

    def stopping(self) -> bool:
        """Whether a stop was asked for."""
        return self._should_stop()

    def report_turn(self, result: AgentResult, turn: AgentTurn) -> None:
        result.turns.append(turn)
        if self._on_turn:
            self._on_turn(turn)

    @staticmethod
    def _finish(result: AgentResult, success: bool, message: str) -> AgentResult:
        result.success = success
        result.message = message
        return result
