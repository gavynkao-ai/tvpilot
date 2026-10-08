from dataclasses import dataclass, field

import pytest

from tvpilot.devices import App, DeviceError, DeviceInfo
from tvpilot.spec import Runner, StepResult, StepStatus, parse_spec

APPS = [App("11", "StreamFlix"), App("22", "TubeView")]


@dataclass
class FakeDevice:
    """Records calls instead of talking to a TV."""

    calls: list[str] = field(default_factory=list)
    foreground: App | None = None
    fail_on: str | None = None

    def info(self) -> DeviceInfo:
        return DeviceInfo("Fake", "F-1", "0", "1.0")

    def press(self, key: str) -> None:
        self._call(f"press {key}")

    def type_text(self, text: str) -> None:
        self._call(f"type {text}")

    def apps(self) -> list[App]:
        return APPS

    def active_app(self) -> App | None:
        return self.foreground

    def launch(self, app_id: str) -> None:
        self._call(f"launch {app_id}")
        self.foreground = next(app for app in APPS if app.id == app_id)

    def _call(self, call: str) -> None:
        if call == self.fail_on:
            raise DeviceError(f"device rejected {call}")
        self.calls.append(call)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self) -> float:
        return self.now


def run(steps: list[object], device: FakeDevice) -> tuple[list[StepResult], FakeClock]:
    clock = FakeClock()
    seen: list[StepResult] = []
    runner = Runner(device, sleep=clock.sleep, clock=clock, on_step=seen.append)
    result = runner.run(parse_spec({"name": "test", "steps": steps}))
    assert result.steps == seen
    return result.steps, clock


def test_executes_steps_in_order() -> None:
    device = FakeDevice()
    steps, clock = run(
        [
            {"press": "Home"},
            {"press": "Down", "repeat": 3, "interval": 0.25},
            {"launch": "tube"},
            {"wait": 2},
            {"type": "hi"},
            {"assert_app": "TubeView"},
        ],
        device,
    )
    assert device.calls == [
        "press Home",
        "press Down",
        "press Down",
        "press Down",
        "launch 22",
        "type hi",
    ]
    assert clock.sleeps == [0.25, 0.25, 2]
    assert all(step.status is StepStatus.PASSED for step in steps)
    assert steps[3].duration == 2


def test_assert_app_matches_id_case_insensitively() -> None:
    device = FakeDevice(foreground=APPS[0])
    steps, _ = run([{"assert_app": "streamflix"}, {"assert_app": "11"}], device)
    assert [step.status for step in steps] == [StepStatus.PASSED] * 2


@pytest.mark.parametrize(
    ("foreground", "message"),
    [
        (None, "expected app 'TubeView', but the home screen is showing"),
        (APPS[0], "expected app 'TubeView', but 'StreamFlix' is in front"),
    ],
)
def test_assert_app_failure(foreground: App | None, message: str) -> None:
    steps, _ = run([{"assert_app": "TubeView"}], FakeDevice(foreground=foreground))
    assert steps[0].status is StepStatus.FAILED
    assert steps[0].message == message


def test_failure_skips_remaining_steps() -> None:
    device = FakeDevice(fail_on="press Select")
    steps, _ = run([{"press": "Up"}, {"press": "Select"}, {"press": "Down"}, {"wait": 1}], device)
    assert [step.status for step in steps] == [
        StepStatus.PASSED,
        StepStatus.FAILED,
        StepStatus.SKIPPED,
        StepStatus.SKIPPED,
    ]
    assert steps[1].message == "device rejected press Select"
    assert device.calls == ["press Up"]


def test_launch_unknown_app_fails_step() -> None:
    steps, _ = run([{"launch": "Radio"}], FakeDevice())
    assert steps[0].status is StepStatus.FAILED
    assert "no installed app matches 'Radio'" in steps[0].message


def test_run_result_summary() -> None:
    clock = FakeClock()
    runner = Runner(FakeDevice(), sleep=clock.sleep, clock=clock)
    result = runner.run(parse_spec({"name": "waits", "steps": [{"wait": 1}, {"wait": 2.5}]}))
    assert result.passed
    assert result.duration == 3.5
    assert result.spec_name == "waits"
