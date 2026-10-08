"""Deterministic execution of a :class:`TestSpec` against a device."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import assert_never

from tvpilot.devices.base import DeviceError, TVDevice, resolve_app
from tvpilot.spec.models import (
    AssertAppStep,
    LaunchStep,
    PressStep,
    Step,
    TestSpec,
    TypeStep,
    WaitStep,
)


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


@dataclass
class RunResult:
    spec_name: str
    steps: list[StepResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(step.status is StepStatus.PASSED for step in self.steps)

    @property
    def duration(self) -> float:
        return sum(step.duration for step in self.steps)


class StepFailed(Exception):
    """A step ran but its expectation was not met."""


class Runner:
    """Runs steps in order; after the first failure the remaining steps are skipped."""

    def __init__(
        self,
        device: TVDevice,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_step: Callable[[StepResult], None] | None = None,
    ) -> None:
        self.device = device
        self._sleep = sleep
        self._clock = clock
        self._on_step = on_step

    def run(self, spec: TestSpec) -> RunResult:
        result = RunResult(spec.name)
        failed = False
        for index, step in enumerate(spec.steps, start=1):
            if failed:
                self._record(result, StepResult(index, step.label(), StepStatus.SKIPPED))
                continue
            start = self._clock()
            try:
                self._execute(step)
            except (StepFailed, DeviceError) as e:
                failed = True
                status, message = StepStatus.FAILED, str(e)
            else:
                status, message = StepStatus.PASSED, ""
            elapsed = self._clock() - start
            self._record(result, StepResult(index, step.label(), status, elapsed, message))
        return result

    def _record(self, result: RunResult, step: StepResult) -> None:
        result.steps.append(step)
        if self._on_step:
            self._on_step(step)

    def _execute(self, step: Step) -> None:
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
        else:
            assert_never(step)

    def _assert_app(self, expected: str) -> None:
        active = self.device.active_app()
        wanted = expected.casefold()
        if active is None:
            raise StepFailed(f"expected app {expected!r}, but the home screen is showing")
        if wanted not in (active.id.casefold(), active.name.casefold()):
            raise StepFailed(f"expected app {expected!r}, but {active.name!r} is in front")
