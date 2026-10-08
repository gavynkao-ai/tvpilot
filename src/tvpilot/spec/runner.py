"""Execution of a :class:`TestSpec` against a device."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import assert_never

from tvpilot.agent.loop import AgentResult, AgentTurn, VisionAgent
from tvpilot.devices.base import DeviceError, TVDevice, resolve_app
from tvpilot.llm.base import Usage
from tvpilot.spec.models import (
    AssertAppStep,
    AssertScreenStep,
    GoalStep,
    LaunchStep,
    PressStep,
    Step,
    TestSpec,
    TypeStep,
    WaitStep,
)
from tvpilot.video.frames import FrameError, FrameSource, encode_jpeg

REPORT_IMAGE_WIDTH = 640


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
    """

    def __init__(
        self,
        device: TVDevice,
        *,
        agent: VisionAgent | None = None,
        screen: FrameSource | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_step: Callable[[StepResult], None] | None = None,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> None:
        self.device = device
        self.agent = agent
        self._should_stop = should_stop
        self.screen = screen or (agent.screen if agent else None)
        self._sleep = sleep
        self._clock = clock
        self._on_step = on_step

    def run(self, spec: TestSpec) -> RunResult:
        result = RunResult(spec.name)
        failed = False
        for index, step in enumerate(spec.steps, start=1):
            if not failed and self._should_stop():
                result.stopped = failed = True
            if failed:
                message = "stopped" if result.stopped else ""
                self._record(
                    result, StepResult(index, step.label(), StepStatus.SKIPPED, 0.0, message)
                )
                continue
            start = self._clock()
            agent: AgentResult | None = None
            try:
                agent = self._execute(step)
            except StepFailed as e:
                failed = True
                status, message, agent = StepStatus.FAILED, str(e), e.agent
            except (DeviceError, FrameError) as e:
                failed = True
                status, message = StepStatus.FAILED, str(e)
            else:
                status, message = StepStatus.PASSED, ""
            elapsed = self._clock() - start
            self._record(
                result,
                StepResult(
                    index,
                    step.label(),
                    status,
                    elapsed,
                    message,
                    screenshot=self._screenshot(),
                    turns=tuple(agent.turns) if agent else (),
                    usage=agent.usage if agent else Usage(),
                ),
            )
        return result

    def _record(self, result: RunResult, step: StepResult) -> None:
        result.steps.append(step)
        if self._on_step:
            self._on_step(step)

    def _screenshot(self) -> bytes | None:
        if self.screen is None:
            return None
        try:
            return encode_jpeg(self.screen.capture(), max_width=REPORT_IMAGE_WIDTH, quality=70)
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
            self.device.launch(app.id)
        elif isinstance(step, TypeStep):
            self.device.type_text(step.type)
        elif isinstance(step, AssertAppStep):
            self._assert_app(step.assert_app)
        elif isinstance(step, GoalStep):
            outcome = self._require_agent().achieve(step.goal, max_steps=step.max_steps)
            if not outcome.success:
                raise StepFailed(outcome.message, outcome)
            return outcome
        elif isinstance(step, AssertScreenStep):
            outcome = self._require_agent().check(step.assert_screen)
            if not outcome.success:
                raise StepFailed(outcome.message, outcome)
            return outcome
        else:
            assert_never(step)
        return None

    def _require_agent(self) -> VisionAgent:
        if self.agent is None:
            raise StepFailed("this step needs a vision model and a screen source")
        return self.agent

    def _assert_app(self, expected: str) -> None:
        active = self.device.active_app()
        wanted = expected.casefold()
        if active is None:
            raise StepFailed(f"expected app {expected!r}, but the home screen is showing")
        if wanted not in (active.id.casefold(), active.name.casefold()):
            raise StepFailed(f"expected app {expected!r}, but {active.name!r} is in front")
