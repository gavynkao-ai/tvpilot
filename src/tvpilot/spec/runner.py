"""Execution of a :class:`TestSpec` against a device."""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import assert_never

from PIL import Image

from tvpilot.agent.loop import AgentResult, AgentTurn, VisionAgent
from tvpilot.devices.base import App, DeviceError, TVDevice, resolve_app
from tvpilot.llm.base import Usage
from tvpilot.logs.session import LineKind, LogLine, LogSession
from tvpilot.menus import MenuStore
from tvpilot.menus.navigator import MenuNavigator
from tvpilot.spec.models import (
    AssertAppStep,
    AssertPlayingStep,
    AssertScreenStep,
    GoalStep,
    GotoStep,
    LaunchStep,
    PressStep,
    ScanMenusStep,
    Step,
    TestSpec,
    TypeStep,
    WaitStep,
)
from tvpilot.video.frames import (
    MOTION_THRESHOLD,
    FrameError,
    FrameSource,
    encode_jpeg,
    signature,
    wait_for_stable,
    watch_motion,
)

REPORT_IMAGE_WIDTH = 640
MAX_LOG_LINES_PER_STEP = 1000  # the latest ones are kept
# After a step that sends keys, wait at most this long for the screen to settle before the
# screenshot and the next step: a real TV drops keys sent while a page is still loading.
SETTLE_TIMEOUT = 4.0
SETTLE_QUIET = 0.8  # a Roku TV pauses up to ~0.6 s while drawing a page
SIM_SETTLE_QUIET = 0.0  # the simulator draws each screen at once
HOME = "home"  # ``assert_app: home`` expects the home screen
APP_POLL_INTERVAL = 0.5
MIN_MOVING_CHECKS = 2  # video counts as playing when it moved in at least this many checks
SETTLE_INTERVAL = 0.2


class StepStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class StepResult:
    index: int
    label: str
    status: StepStatus
    duration: float = 0.0
    message: str = ""
    screenshot: bytes | None = None  # JPEG of the screen after the step
    turns: tuple[AgentTurn, ...] = ()  # vision agent trace, for goal / assert_screen steps
    usage: Usage = Usage()
    logs: tuple[LogLine, ...] = ()  # debug log lines received while the step ran
    started: float = 0.0  # when the step began, in seconds since the epoch (like log lines)


@dataclass
class RunResult:
    spec_name: str
    steps: list[StepResult] = field(default_factory=list)
    stopped: bool = False  # stopped on request before all steps ran

    @property
    def passed(self) -> bool:
        return all(step.status is StepStatus.PASSED for step in self.steps)

    @property
    def duration(self) -> float:
        return sum(step.duration for step in self.steps)

    @property
    def usage(self) -> Usage:
        return sum((step.usage for step in self.steps), Usage())


class StepFailed(Exception):
    """A step ran but its expectation was not met."""

    def __init__(self, message: str, agent: AgentResult | None = None) -> None:
        super().__init__(message)
        self.agent = agent


class Runner:
    """Runs steps in order; after the first failure the remaining steps are skipped.

    With a ``screen``, a screenshot is kept after every step for reports. With an ``agent``,
    ``goal`` and ``assert_screen`` steps can run (and the agent's screen is used by default).
    With ``menus`` (where app menus are remembered), ``scan_menus`` and ``goto`` steps can run,
    and with an agent as well, a ``launch`` of an app whose menus are not remembered yet scans
    them first (unless ``scan_new_apps`` is false); a scan that fails does not fail the launch.
    With ``logs``, each step keeps the log lines received while it ran, and fails if one of them
    matches the spec's ``fail_on_log`` patterns. With a screen, steps that send keys end once
    the screen has reacted and settled (at most ``settle_timeout`` seconds).
    """

    def __init__(
        self,
        device: TVDevice,
        *,
        agent: VisionAgent | None = None,
        screen: FrameSource | None = None,
        logs: Sequence[LogSession] = (),
        menus: MenuStore | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,  # stamps steps, to line them up with logs
        on_step: Callable[[StepResult], None] | None = None,
        should_stop: Callable[[], bool] = lambda: False,
        settle_timeout: float = SETTLE_TIMEOUT,
        settle_quiet: float = SETTLE_QUIET,
        scan_new_apps: bool = True,
    ) -> None:
        self.device = device
        self.agent = agent
        self._should_stop = should_stop
        self.screen = screen or (agent.screen if agent else None)
        self.logs = tuple(logs)
        self.menus = menus
        self._sleep = sleep
        self._clock = clock
        self._wall_clock = wall_clock
        self._on_step = on_step
        self.settle_timeout = settle_timeout
        self.settle_quiet = settle_quiet
        self.scan_new_apps = scan_new_apps

    def run(self, spec: TestSpec) -> RunResult:
        result = RunResult(spec.name)
        failed = False
        patterns = [re.compile(pattern) for pattern in spec.fail_on_log]
        problem = ""
        if patterns and not self.logs:
            problem = "this spec checks the logs (fail_on_log), but no log source is open"
        for index, step in enumerate(spec.steps, start=1):
            if problem:
                failed = True
                failure = StepResult(index, step.label(), StepStatus.FAILED, 0.0, problem)
                self._record(result, failure)
                problem = ""
                continue
            if not failed and self._should_stop():
                result.stopped = failed = True
            if failed:
                message = "stopped" if result.stopped else ""
                self._record(
                    result, StepResult(index, step.label(), StepStatus.SKIPPED, 0.0, message)
                )
                continue
            start = self._clock()
            started_at = self._wall_clock()
            cursors = [session.next_id for session in self.logs]
            agent: AgentResult | None = None
            frame: Image.Image | None = None
            try:
                before = self._signature() if _sends_keys(step) else None
                agent = self._execute(step)
                if before is not None:
                    frame = self._settle(before)
            except StepFailed as e:
                failed = True
                status, message, agent = StepStatus.FAILED, str(e), e.agent
            except (DeviceError, FrameError) as e:
                failed = True
                status, message = StepStatus.FAILED, str(e)
            else:  # a launch's first scan may have failed without failing the launch
                status, message = StepStatus.PASSED, "" if agent is None else agent.message
            elapsed = self._clock() - start
            logs = self._logs_since(cursors)
            match = _first_match(logs, patterns)
            if match and status is StepStatus.PASSED:
                failed = True
                status, message = StepStatus.FAILED, match
            self._record(
                result,
                StepResult(
                    index,
                    step.label(),
                    status,
                    elapsed,
                    message,
                    screenshot=self._screenshot(frame),
                    turns=tuple(agent.turns) if agent else (),
                    usage=agent.usage if agent else Usage(),
                    logs=logs,
                    started=started_at,
                ),
            )
        return result

    def _record(self, result: RunResult, step: StepResult) -> None:
        result.steps.append(step)
        if self._on_step:
            self._on_step(step)

    def _logs_since(self, cursors: list[int]) -> tuple[LogLine, ...]:
        lines = [
            line
            for session, cursor in zip(self.logs, cursors, strict=True)
            for line in session.lines_since(cursor)
        ]
        lines.sort(key=lambda line: line.time)
        return tuple(lines[-MAX_LOG_LINES_PER_STEP:])

    def _screenshot(self, frame: Image.Image | None = None) -> bytes | None:
        if self.screen is None:
            return None
        try:
            frame = frame or self.screen.capture()
        except FrameError:
            return None
        return encode_jpeg(frame, max_width=REPORT_IMAGE_WIDTH, quality=70)

    def _signature(self) -> Image.Image | None:
        if self.screen is None or self.settle_timeout <= 0:
            return None
        try:
            return signature(self.screen.capture())
        except FrameError:
            return None

    def _settle(self, before: Image.Image) -> Image.Image | None:
        assert self.screen is not None
        try:
            return wait_for_stable(
                self.screen,
                timeout=self.settle_timeout,
                interval=SETTLE_INTERVAL,
                quiet=self.settle_quiet,
                changed_from=before,
                sleep=self._sleep,
                clock=self._clock,
            )
        except FrameError:
            return None

    def _execute(self, step: Step) -> AgentResult | None:
        if isinstance(step, PressStep):
            for n in range(step.repeat):
                if n:
                    self._sleep(step.interval)
                self.device.press(step.press)
        elif isinstance(step, WaitStep):
            self._sleep(step.wait)
        elif isinstance(step, LaunchStep):
            app = resolve_app(step.launch, self.device.apps())
            if self._is_new(app):
                return self._first_scan(app)
            self.device.launch(app.id)
        elif isinstance(step, TypeStep):
            self.device.type_text(step.type)
        elif isinstance(step, AssertAppStep):
            self._assert_app(step)
        elif isinstance(step, GoalStep | AssertScreenStep):
            return self._ask_agent(step)
        elif isinstance(step, AssertPlayingStep):
            self._assert_playing(step)
        elif isinstance(step, ScanMenusStep | GotoStep):
            return self._walk_menus(step)
        else:
            assert_never(step)
        return None

    def _ask_agent(self, step: GoalStep | AssertScreenStep) -> AgentResult:
        agent = self._require_agent()
        if isinstance(step, GoalStep):
            outcome = agent.achieve(step.goal, max_steps=step.max_steps)
        else:
            outcome = agent.check(step.assert_screen)
        if not outcome.success:
            raise StepFailed(outcome.message, outcome)
        return outcome

    def _walk_menus(self, step: ScanMenusStep | GotoStep) -> AgentResult:
        agent = self._require_agent()
        if self.menus is None:
            raise StepFailed("this step needs a data folder to remember app menus in")
        navigator = self._navigator(agent, self.menus)
        if isinstance(step, ScanMenusStep):
            outcome = navigator.scan(step.scan_menus)
        else:
            outcome = navigator.goto(step.goto, step.app, select=step.select)
        if not outcome.success:
            raise StepFailed(outcome.message, outcome)
        return outcome

    def _navigator(self, agent: VisionAgent, menus: MenuStore) -> MenuNavigator:
        return MenuNavigator(agent, menus, clock=self._clock, wall_clock=self._wall_clock)

    def _is_new(self, app: App) -> bool:
        """Whether launching ``app`` should scan its menus first: none are remembered yet."""
        if not self.scan_new_apps or self.agent is None or self.menus is None:
            return False
        return self.menus.get(app.id) is None

    def _first_scan(self, app: App) -> AgentResult:
        """Open a new app by scanning its menus (the scan launches it). A failed scan only
        leaves a message: the app is opened anyway."""
        assert self.agent is not None
        assert self.menus is not None
        outcome = self._navigator(self.agent, self.menus).scan(app.id)
        if outcome.success:
            outcome.message = f"first time in {app.name}: {outcome.message}"
            return outcome
        outcome.message = f"opened {app.name}, but scanning its menus failed: {outcome.message}"
        active = self.device.active_app()
        if active is None or active.id != app.id:
            self.device.launch(app.id)
        return outcome

    def _require_agent(self) -> VisionAgent:
        if self.agent is None:
            raise StepFailed("this step needs a vision model and a screen source")
        return self.agent

    def _assert_playing(self, step: AssertPlayingStep) -> None:
        if self.screen is None:
            raise StepFailed("assert_playing needs a screen source")
        changes = watch_motion(self.screen, seconds=step.seconds, sleep=self._sleep)
        moving = sum(change >= MOTION_THRESHOLD for change in changes)
        playing = moving >= MIN_MOVING_CHECKS
        if playing != step.assert_playing:
            expected = "playing" if step.assert_playing else "paused or still"
            seen = "moving" if playing else "still"
            raise StepFailed(
                f"expected video {expected}, but the picture was {seen}: it moved in {moving} "
                f"of {len(changes)} checks over {step.seconds:g} s"
            )

    def _assert_app(self, step: AssertAppStep) -> None:
        """Check the foreground app, asking again until it matches or the timeout passes."""
        deadline = self._clock() + step.timeout
        while True:
            problem = _app_mismatch(self.device.active_app(), step.assert_app)
            if not problem:
                return
            if self._clock() >= deadline or self._should_stop():
                raise StepFailed(problem)
            self._sleep(APP_POLL_INTERVAL)


def _first_match(lines: Sequence[LogLine], patterns: Sequence[re.Pattern[str]]) -> str:
    """A failure message for the first received line that matches a pattern, or ``""``."""
    for line in lines:
        if line.kind is not LineKind.RX:
            continue
        for pattern in patterns:
            if pattern.search(line.text):
                where = f" ({line.source})" if line.source else ""
                return f"log{where} matched {pattern.pattern!r}: {line.text[:200]}"
    return ""


def _app_mismatch(active: App | None, expected: str) -> str:
    """Why ``active`` is not the ``expected`` app, or ``""`` when it is."""
    wanted = expected.casefold()
    if wanted == HOME:
        return f"expected the home screen, but {active.name!r} is in front" if active else ""
    if active is None:
        return f"expected app {expected!r}, but the home screen is showing"
    if wanted not in (active.id.casefold(), active.name.casefold()):
        return f"expected app {expected!r}, but {active.name!r} is in front"
    return ""


def _sends_keys(step: Step) -> bool:
    return isinstance(step, PressStep | LaunchStep | TypeStep)
