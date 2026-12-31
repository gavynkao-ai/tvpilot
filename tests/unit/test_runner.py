import io
from dataclasses import dataclass, field

import pytest
from PIL import Image

from tvpilot.devices import App, DeviceError, DeviceInfo
from tvpilot.spec import Check, Runner, StepResult, StepStatus, parse_spec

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


# --- vision steps --------------------------------------------------------------------------


class StaticScreen:
    def __init__(self) -> None:
        self.image = Image.new("RGB", (1280, 720), (40, 40, 60))

    def capture(self) -> Image.Image:
        return self.image


def agent_runner(replies: list[object]) -> tuple[Runner, FakeDevice]:
    from tvpilot.agent import AgentSettings, VisionAgent  # noqa: PLC0415
    from tvpilot.llm import ScriptedModel  # noqa: PLC0415

    device = FakeDevice()
    settings = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0)
    model = ScriptedModel(replies)  # type: ignore[arg-type]
    times = iter(range(1000, 2000))
    agent = VisionAgent(
        device,
        StaticScreen(),
        model,
        settings=settings,
        sleep=lambda _: None,
        wall_clock=lambda: float(next(times)),
    )
    runner = Runner(device, agent=agent, sleep=lambda _: None, wall_clock=lambda: 500.0)
    return runner, device


def test_vision_steps_without_agent_fail() -> None:
    steps, _ = run([{"goal": "open settings"}, {"press": "Home"}], FakeDevice())
    assert steps[0].status is StepStatus.FAILED
    assert steps[0].message == "this step needs a vision model and a screen source"
    assert steps[1].status is StepStatus.SKIPPED


def test_goal_step_records_trace_and_usage() -> None:
    runner, device = agent_runner(
        [
            {"observation": "home", "reasoning": "r", "action": "press", "keys": ["Down"]},
            {"observation": "done", "reasoning": "visible", "action": "done"},
        ]
    )
    result = runner.run(parse_spec({"name": "g", "steps": [{"goal": "open it", "max_steps": 3}]}))
    step = result.steps[0]
    assert step.status is StepStatus.PASSED
    assert step.label == "goal: open it"
    assert [turn.action for turn in step.turns] == ["press Down", "done"]
    assert step.usage.total == 240
    assert result.usage.total == 240
    assert step.screenshot is not None
    assert device.calls == ["press Down"]
    # Wall-clock times, to line the steps and screens up with log lines.
    assert step.started == 500.0
    assert [turn.time for turn in step.turns] == [1000.0, 1001.0]


def test_failed_goal_keeps_trace() -> None:
    fail = {"observation": "x", "reasoning": "impossible", "action": "fail"}
    runner, _ = agent_runner([fail, fail])  # giving up at once is asked again first
    result = runner.run(parse_spec({"name": "g", "steps": [{"goal": "fly"}]}))
    assert result.steps[0].status is StepStatus.FAILED
    assert result.steps[0].message == "agent gave up: impossible"
    assert len(result.steps[0].turns) == 1


@pytest.mark.parametrize(
    ("passed", "status"), [(True, StepStatus.PASSED), (False, StepStatus.FAILED)]
)
def test_assert_screen_step(passed: bool, status: StepStatus) -> None:
    runner, _ = agent_runner([{"passed": passed, "reason": "because"}])
    result = runner.run(parse_spec({"name": "a", "steps": [{"assert_screen": "home"}]}))
    assert result.steps[0].status is status
    assert len(result.steps[0].turns) == 1


def test_screenshot_after_every_step_and_frame_errors_are_tolerated() -> None:
    from tvpilot.video import FrameError  # noqa: PLC0415

    class FlakyScreen(StaticScreen):
        calls = 0

        def capture(self) -> Image.Image:
            self.calls += 1
            if self.calls == 2:
                raise FrameError("glitch")
            return self.image

    runner = Runner(FakeDevice(), screen=FlakyScreen(), sleep=lambda _: None, settle_timeout=0)
    result = runner.run(parse_spec({"name": "s", "steps": [{"press": "Up"}] * 3}))
    assert [step.screenshot is not None for step in result.steps] == [True, False, True]


def test_key_steps_wait_for_the_screen_to_react_and_settle() -> None:
    """A real TV redraws a moment after the key, then animates; the next step waits for both."""
    old, moving, new = (Image.new("RGB", (64, 36), color) for color in ("black", "gray", "white"))

    class SlowTV(StaticScreen):
        def __init__(self) -> None:
            super().__init__()
            self.frames: list[Image.Image] = []

        def capture(self) -> Image.Image:
            return self.frames.pop(0) if self.frames else self.image

    screen = SlowTV()
    device = FakeDevice()
    now = [0.0]

    def press(key: str) -> None:
        device.calls.append(f"press {key}")
        # Before the step: old. Then two frames of the old screen, an animation, the new screen.
        screen.frames = [old, old, moving, new]
        screen.image = new

    device.press = press  # type: ignore[method-assign]
    screen.frames = [old]
    runner = Runner(
        device,
        screen=screen,
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        clock=lambda: now[0],
    )
    result = runner.run(parse_spec({"name": "s", "steps": [{"press": "Down"}]}))
    assert result.steps[0].status is StepStatus.PASSED
    assert screen.frames == []  # it looked past the two unchanged frames and the animation
    shot = Image.open(io.BytesIO(result.steps[0].screenshot or b""))
    assert shot.getpixel((0, 0)) == (255, 255, 255)


def test_stop_request_skips_remaining_steps() -> None:
    device = FakeDevice()
    runner = Runner(device, sleep=lambda _: None, should_stop=lambda: len(device.calls) >= 1)
    result = runner.run(parse_spec({"name": "s", "steps": [{"press": "Up"}] * 3}))
    assert result.stopped
    assert not result.passed
    assert [step.status for step in result.steps] == [
        StepStatus.PASSED,
        StepStatus.SKIPPED,
        StepStatus.SKIPPED,
    ]
    assert result.steps[1].message == "stopped"


def test_assert_app_home() -> None:
    device = FakeDevice()
    runner = Runner(device, sleep=lambda _: None)
    spec = parse_spec({"name": "s", "steps": [{"assert_app": "Home"}]})
    assert runner.run(spec).steps[0].status is StepStatus.PASSED
    device.foreground = App("12", "StreamFlix")
    spec = parse_spec({"name": "s", "steps": [{"assert_app": "Home", "timeout": 0}]})
    failed = runner.run(spec).steps[0]
    assert failed.status is StepStatus.FAILED
    assert failed.message == "expected the home screen, but 'StreamFlix' is in front"


def test_assert_app_waits_for_the_app_to_come_up() -> None:
    """After Home a real Roku TV still reports the old app for about a second."""
    device = FakeDevice(foreground=App("12", "StreamFlix"))
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds
        if now[0] >= 1.5:
            device.foreground = None

    runner = Runner(device, sleep=sleep, clock=lambda: now[0])
    spec = parse_spec({"name": "s", "steps": [{"assert_app": "home"}, {"assert_app": "x"}]})
    result = runner.run(spec)
    assert [step.status for step in result.steps] == [StepStatus.PASSED, StepStatus.FAILED]
    assert now[0] == 1.5 + 5.0  # the second one gave up after its 5 s timeout


class Frames:
    """Plays the given frames in order, then keeps showing the last one."""

    def __init__(self, *colors: str) -> None:
        self.images = [Image.new("RGB", (64, 36), color) for color in colors]

    def capture(self) -> Image.Image:
        return self.images.pop(0) if len(self.images) > 1 else self.images[0]


@pytest.mark.parametrize(
    ("frames", "playing"),
    [
        (["red", "blue"] * 4, True),
        (["gray"], False),
        (["gray", "gray", "white"], False),  # one change, like a clock ticking over
        (["red", "blue", "blue", "blue", "blue", "green", "green"], True),  # a still shot
    ],
)
def test_assert_playing(frames: list[str], playing: bool) -> None:
    for expected in (True, False):
        runner = Runner(FakeDevice(), screen=Frames(*frames), sleep=lambda _: None)
        step = {"assert_playing": expected}
        result = runner.run(parse_spec({"name": "s", "steps": [step]})).steps[0]
        assert (result.status is StepStatus.PASSED) == (expected == playing)
        if expected != playing:
            assert result.message.startswith(
                f"expected video {'playing' if expected else 'paused or still'}, but the picture"
            )
            assert "of 6 checks over 3 s" in result.message


def test_assert_playing_needs_a_screen() -> None:
    runner = Runner(FakeDevice(), sleep=lambda _: None)
    result = runner.run(parse_spec({"name": "s", "steps": [{"assert_playing": True}]}))
    assert result.steps[0].message == "assert_playing needs a screen source"


# --- the check after each step ---


def check_runner(device: FakeDevice, screen: StaticScreen | None = None) -> Runner:
    clock = FakeClock()
    return Runner(device, screen=screen, sleep=clock.sleep, clock=clock)


def run_one(runner: Runner, step: dict[str, object]) -> StepResult:
    return runner.run(parse_spec({"name": "s", "steps": [step]})).steps[0]


class ReactingTV(FakeDevice):
    """Leaves the app on Home, and shows a new screen for every key but Up."""

    def __init__(self, screen: StaticScreen, foreground: App | None = None) -> None:
        super().__init__(foreground=foreground)
        self.screen = screen

    def press(self, key: str) -> None:
        super().press(key)
        if key == "Home":
            self.foreground = None
        if key != "Up":
            self.screen.image = Image.new("RGB", (1280, 720), (200, 200, 200))


def test_launch_and_home_are_checked_with_the_tv() -> None:
    device = ReactingTV(StaticScreen())
    runner = check_runner(device)
    launched = run_one(runner, {"launch": "TubeView"})
    assert launched.check == Check(True, "the TV reports that the app is open")
    home = run_one(runner, {"press": "Home"})
    assert home.check == Check(True, "the TV reports the home screen")


def test_launch_that_does_not_open_the_app_fails() -> None:
    device = FakeDevice()
    device.launch = lambda app_id: None  # type: ignore[method-assign]
    step = run_one(check_runner(device), {"launch": "TubeView"})
    assert step.status is StepStatus.FAILED
    assert step.message == "expected app 'TubeView', but the home screen is showing"
    assert step.check is None


def test_home_that_stays_in_the_app_fails() -> None:
    step = run_one(check_runner(FakeDevice(foreground=APPS[0])), {"press": "Home"})
    assert step.status is StepStatus.FAILED
    assert step.message == "expected the home screen, but 'StreamFlix' is in front"


def test_home_is_only_unconfirmed_when_the_tv_does_not_answer() -> None:
    class Silent(FakeDevice):
        def active_app(self) -> App | None:
            raise DeviceError("timed out")

    step = run_one(check_runner(Silent()), {"press": "Home"})
    assert step.status is StepStatus.PASSED
    assert step.check == Check(False, "the TV did not answer which app is open")


@pytest.mark.parametrize(
    ("step", "status", "check"),
    [
        ({"press": "Down"}, "passed", Check(True, "the screen changed")),
        ({"press": "Up"}, "passed", Check(False, "the screen did not change")),
        ({"press": "Down", "expect_change": True}, "passed", Check(True, "the screen changed")),
        ({"press": "Up", "expect_change": True}, "failed", None),
        ({"press": "Down", "expect_change": False}, "failed", None),
        (
            {"press": "Up", "expect_change": False},
            "passed",
            Check(True, "the screen stayed the same, as expected"),
        ),
    ],
)
def test_keys_are_checked_on_the_screen(
    step: dict[str, object], status: str, check: Check | None
) -> None:
    screen = StaticScreen()
    result = run_one(check_runner(ReactingTV(screen), screen), step)
    assert (result.status.value, result.check) == (status, check)


def test_a_moving_screen_proves_nothing() -> None:
    class Video(StaticScreen):
        def capture(self) -> Image.Image:
            self.image = Image.eval(self.image, lambda v: 255 - v)
            return self.image

    result = run_one(check_runner(FakeDevice(), Video()), {"press": "Down", "expect_change": True})
    assert result.status is StepStatus.PASSED
    assert result.check is not None
    assert not result.check.confirmed


def test_expect_change_needs_a_screen() -> None:
    result = run_one(check_runner(FakeDevice()), {"press": "Down", "expect_change": True})
    assert result.message == "expect_change needs a screen source"


@pytest.mark.parametrize("passed", [True, False])
def test_expect_asks_the_vision_model(passed: bool) -> None:
    runner, _ = agent_runner([{"reason": "Settings is open", "passed": passed}])
    runner.settle_timeout = 0
    spec = {"name": "s", "steps": [{"press": "Select", "expect": "Settings is open"}]}
    assert parse_spec(spec).needs_vision
    step = runner.run(parse_spec(spec)).steps[0]
    assert len(step.turns) == 1
    if passed:
        assert step.check == Check(True, "Settings is open")
    else:
        assert step.status is StepStatus.FAILED
        assert step.message == "expected 'Settings is open': Settings is open"
