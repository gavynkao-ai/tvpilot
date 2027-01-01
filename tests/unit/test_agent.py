from typing import Any

import pytest
from PIL import Image

from tvpilot.agent import AgentAction, AgentSettings, AgentTurn, Verdict, VisionAgent
from tvpilot.agent.actions import parse_reply
from tvpilot.agent.loop import named_apps
from tvpilot.devices import App, RokuDevice
from tvpilot.devices.simulator import Screen, SimulatedTV
from tvpilot.llm import ScriptedModel, Usage
from tvpilot.video import SimulatorFrameSource

FAST = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0)


def press(*keys: str, saw: str = "screen") -> dict[str, Any]:
    return {"observation": saw, "reasoning": "go", "action": "press", "keys": list(keys)}


def finish(action: str = "done", why: str = "goal visible") -> dict[str, Any]:
    return {"observation": "screen", "reasoning": why, "action": action}


def make_agent(
    tv: SimulatedTV, roku: RokuDevice, replies: list[Any], settings: AgentSettings = FAST
) -> tuple[VisionAgent, ScriptedModel, list[AgentTurn]]:
    model = ScriptedModel(replies)
    turns: list[AgentTurn] = []
    agent = VisionAgent(
        roku,
        SimulatorFrameSource(tv),
        model,
        settings=settings,
        on_turn=turns.append,
        sleep=lambda _: None,
    )
    return agent, model, turns


def test_reaches_goal_on_simulator(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, model, turns = make_agent(
        tv,
        roku,
        [
            press("Down", "Right", "Select"),
            press("Down", "Select", "Select"),
            press("Down", "Down", "Select"),
            finish(),
        ],
    )
    result = agent.achieve("Set picture mode to Movie")
    assert result.success
    assert result.message == "goal visible"
    assert tv.selections == {"Picture mode": "Movie"}
    assert [turn.action for turn in result.turns] == [
        "press Down, Right, Select",
        "press Down, Select, Select",
        "press Down, Down, Select",
        "done",
    ]
    assert turns == result.turns
    assert result.usage == Usage(400, 80)
    # Every request carries the goal and a JPEG screenshot.
    for call in model.calls:
        assert "Goal: Set picture mode to Movie" in call.prompt
        assert call.images[0][:2] == b"\xff\xd8"
        assert call.json_schema is not None


def test_history_is_sent_back(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, model, _ = make_agent(tv, roku, [press("Right", saw="home"), finish()])
    agent.achieve("x")
    assert "1. saw: home | did: press Right" in model.calls[1].prompt
    assert "Turn 2 of 15." in model.calls[1].prompt


def test_agent_can_give_up(tv: SimulatedTV, roku: RokuDevice) -> None:
    # Giving up before trying is sent back once; the second answer stands.
    agent, model, _ = make_agent(tv, roku, [finish("fail", "there is no Bluetooth menu")] * 2)
    result = agent.achieve("Turn on Bluetooth")
    assert not result.success
    assert result.message == "agent gave up: there is no Bluetooth menu"
    assert "you have hardly tried yet" in model.calls[1].prompt


def test_giving_up_after_trying_is_taken_at_its_word(tv: SimulatedTV, roku: RokuDevice) -> None:
    replies = [press("Right"), press("Left"), press("Down"), finish("fail", "no such menu")]
    agent, model, _ = make_agent(tv, roku, replies)
    result = agent.achieve("Turn on Bluetooth")
    assert result.message == "agent gave up: no such menu"
    assert len(model.calls) == 4


def test_a_premature_fail_can_be_replaced(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, _, _ = make_agent(tv, roku, [finish("fail", "not on screen"), press("Down"), finish()])
    result = agent.achieve("x")
    assert result.success
    assert [turn.action for turn in result.turns] == ["press Down", "done"]


def test_wait_action_sleeps(tv: SimulatedTV, roku: RokuDevice) -> None:
    slept: list[float] = []
    agent = VisionAgent(
        roku,
        SimulatorFrameSource(tv),
        ScriptedModel([{**finish("wait"), "seconds": 2.5}, finish()]),
        settings=FAST,
        sleep=slept.append,
    )
    assert agent.achieve("x").success
    assert 2.5 in slept


def test_step_limit(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, _, _ = make_agent(tv, roku, [press("Right"), press("Left")])
    result = agent.achieve("x", max_steps=2)
    assert not result.success
    assert result.message == "goal not reached within 2 turns"
    assert len(result.turns) == 2


def test_stops_when_screen_stops_changing(tv: SimulatedTV, roku: RokuDevice) -> None:
    # "Left" on the first tile changes nothing.
    settings = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0, max_unchanged=2)
    agent, model, _ = make_agent(tv, roku, [press("Left")] * 5, settings)
    result = agent.achieve("x")
    assert not result.success
    assert result.message == "the screen stopped changing for 2 turns"
    assert (
        "did not change after your last keys (Left). Pressing them again" in model.calls[1].prompt
    )


def test_token_budget(tv: SimulatedTV, roku: RokuDevice) -> None:
    settings = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0, max_tokens=150)
    agent, _, _ = make_agent(tv, roku, [press("Right"), press("Left"), finish()], settings)
    result = agent.achieve("x")
    assert result.message == "token budget of 150 exceeded"
    assert len(result.turns) == 2


def test_invalid_reply_is_retried_once(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, model, _ = make_agent(tv, roku, ["I think we should press OK", finish()])
    result = agent.achieve("x")
    assert result.success
    assert (
        "Your previous reply was invalid (reply contains no JSON object)" in model.calls[1].prompt
    )
    assert result.turns[0].usage == Usage(200, 40)  # both attempts counted


def test_invalid_reply_twice_fails(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, _, _ = make_agent(tv, roku, [press("PowerOff"), press("PowerOff")])
    result = agent.achieve("x")
    assert not result.success
    assert result.message == "model error: invalid reply twice: keys not allowed: PowerOff"
    assert tv.power_on


def test_model_error(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, _, _ = make_agent(tv, roku, [])
    result = agent.achieve("x")
    assert result.message == "model error: scripted model has no replies left"


def test_blank_screen_note(tv: SimulatedTV, roku: RokuDevice) -> None:
    tv.press("PowerOff")
    agent, model, _ = make_agent(tv, roku, [finish("fail", "TV is off")])
    agent.achieve("x")
    assert "The screen is black" in model.calls[0].prompt


@pytest.mark.parametrize(("passed", "action"), [(True, "pass"), (False, "fail")])
def test_check(tv: SimulatedTV, roku: RokuDevice, passed: bool, action: str) -> None:
    agent, model, _ = make_agent(tv, roku, [{"passed": passed, "reason": "home is shown"}])
    result = agent.check("The home screen is showing")
    assert result.success is passed
    assert result.message == "home is shown"
    assert result.turns[0].action == action
    assert "Statement: The home screen is showing" in model.calls[0].prompt


def test_check_model_error(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, _, _ = make_agent(tv, roku, ["nonsense", "still nonsense"])
    result = agent.check("x")
    assert not result.success
    assert result.message.startswith("model error: invalid reply twice")


def test_agent_settles_before_looking(tv: SimulatedTV, roku: RokuDevice) -> None:
    frames = [Image.new("RGB", (64, 36), (n * 80,) * 3) for n in range(4)]

    class Animated:
        captures = 0

        def capture(self) -> Image.Image:
            frame = frames[min(self.captures, 3)]
            self.captures += 1
            return frame

    source = Animated()
    agent = VisionAgent(
        roku,
        source,
        ScriptedModel([finish()]),
        settings=AgentSettings(settle_interval=0.1),
        sleep=lambda _: None,
    )
    agent.achieve("x")
    assert source.captures >= 4


# --- reply parsing -------------------------------------------------------------------------


def test_parse_reply_tolerates_fences_and_prose() -> None:
    text = 'Sure!\n```json\n{"passed": true, "reason": "ok"}\n```'
    assert parse_reply(text, Verdict) == Verdict(passed=True, reason="ok")


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"observation": "", "reasoning": "", "action": "jump"}, "action: Input should be"),
        ({"observation": "", "reasoning": "", "action": "press"}, "'press' needs 1 to 5 keys"),
        ({**press("Up"), "keys": ["Down"] * 6 + ["PowerOff"]}, "keys not allowed: PowerOff"),
        (press("Teleport"), "unknown remote key"),
        (press("InputHDMI1"), "keys not allowed: InputHDMI1"),
        ({**finish("wait"), "seconds": 0}, "'wait' needs seconds"),
        ({**finish("wait"), "seconds": 60}, "'wait' needs seconds"),
        ({"observation": "", "reasoning": " ", "action": "fail"}, "'fail' needs the reason"),
        ({"observation": "", "reasoning": "", "action": "launch"}, "'launch' needs the app"),
    ],
)
def test_parse_reply_rejects_bad_actions(reply: dict[str, Any], error: str) -> None:
    import json  # noqa: PLC0415

    with pytest.raises(ValueError, match=error):
        parse_reply(json.dumps(reply), AgentAction)


def test_a_bare_action_without_explanations_is_accepted() -> None:
    """Small local models often leave out observation and reasoning; the action still counts,
    and is still checked."""
    action = parse_reply('{"action": "press", "keys": ["Back"]}', AgentAction)
    assert (action.summary(), action.observation, action.reasoning) == ("press Back", "", "")
    assert parse_reply('{"passed": false}', Verdict) == Verdict(passed=False, reason="")
    with pytest.raises(ValueError, match="keys not allowed: PowerOff"):
        parse_reply('{"action": "press", "keys": ["PowerOff"]}', AgentAction)


def test_too_many_keys_presses_the_first_five() -> None:
    action = AgentAction(observation="", reasoning="", action="press", keys=["Down"] * 7)
    assert action.keys == ["Down"] * 5


def test_action_keys_are_normalized() -> None:
    action = parse_reply(
        '{"observation":"","reasoning":"","action":"press","keys":["ok"]}', AgentAction
    )
    assert action.keys == ["Select"]
    assert action.summary() == "press Select"


def test_screen_after_goal(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, _, _ = make_agent(tv, roku, [press("Select"), finish()])
    agent.achieve("Open StreamFlix")
    assert tv.screen is Screen.APP


def test_agent_stops_on_request(tv: SimulatedTV, roku: RokuDevice) -> None:
    model = ScriptedModel([press("Right"), press("Right")])
    asked = iter([False, True])
    agent = VisionAgent(
        roku,
        SimulatorFrameSource(tv),
        model,
        settings=FAST,
        should_stop=lambda: next(asked),
        sleep=lambda _: None,
    )
    result = agent.achieve("x")
    assert result.message == "stopped"
    assert len(result.turns) == 1


def test_agent_launches_an_app_by_name(tv: SimulatedTV, roku: RokuDevice) -> None:
    launch = {"observation": "home", "reasoning": "open it", "action": "launch", "app": "tubeview"}
    agent, model, _ = make_agent(tv, roku, [launch, finish()])
    result = agent.achieve("Open TubeView")
    assert result.success
    assert [turn.action for turn in result.turns] == ["launch TubeView", "done"]
    assert roku.active_app() is not None
    assert roku.active_app().name == "TubeView"  # type: ignore[union-attr]
    # The prompt and the schema offer the TV's apps.
    assert "TubeView" in model.calls[0].system
    assert model.calls[0].json_schema is not None
    assert "launch" in str(model.calls[0].json_schema)


def test_launching_an_unknown_app_is_asked_again(tv: SimulatedTV, roku: RokuDevice) -> None:
    unknown = {"observation": "", "reasoning": "", "action": "launch", "app": "Tubi"}
    known = {**unknown, "app": "NewsNow"}
    agent, model, _ = make_agent(tv, roku, [unknown, known, finish()])
    result = agent.achieve("Open NewsNow")
    assert result.turns[0].action == "launch NewsNow"
    assert "no installed app matches 'Tubi'" in model.calls[1].prompt
    assert "launch one of: NewsNow" in model.calls[1].prompt


def test_a_screen_seen_before_is_pointed_out(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, model, _ = make_agent(tv, roku, [press("Right"), press("Left"), press("Down"), finish()])
    agent.achieve("x")
    assert "same screen" not in model.calls[1].prompt
    assert "same screen as at turn 1, where you did: press Right" in model.calls[2].prompt
    assert "3. saw: screen | did: press Down (the screen of turn 1 again)" in model.calls[3].prompt


def test_repeating_a_circle_is_sent_back_once(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, model, _ = make_agent(
        tv, roku, [press("Right"), press("Left"), press("Right"), press("Down"), finish()]
    )
    result = agent.achieve("x")
    assert [turn.action for turn in result.turns] == [
        "press Right",
        "press Left",
        "press Down",
        "done",
    ]
    assert "has not reached the goal" in model.calls[3].prompt


def test_only_apps_the_goal_names_can_be_launched(tv: SimulatedTV, roku: RokuDevice) -> None:
    agent, model, _ = make_agent(tv, roku, [finish()])
    agent.achieve("a live channel is playing")
    assert '"launch"' not in model.calls[0].system
    assert "launch" not in str(model.calls[0].json_schema)


@pytest.mark.parametrize(
    ("goal", "names"),
    [
        ("a live channel is playing", []),
        ("a live channel is playing in Tubi", ["Tubi - Free Movies & TV"]),
        ("在Tubi播放Live節目", ["Tubi - Free Movies & TV"]),
        ("Prime Video's home is open", ["Prime Video"]),
        ("set the volume to maximum", []),
    ],
)
def test_named_apps(goal: str, names: list[str]) -> None:
    apps = [
        App("1", "Tubi - Free Movies & TV"),
        App("2", "Fubo: Watch Live TV & Sports"),
        App("3", "Prime Video"),
        App("4", "Max"),
    ]
    assert [app.name for app in named_apps(goal, apps)] == names


def test_the_same_key_many_times_is_pointed_out(roku: RokuDevice) -> None:
    class Scrolling:
        """A screen that looks different after every key, like a long row of posters."""

        def __init__(self) -> None:
            self.shown = 0

        def capture(self) -> Image.Image:
            image = Image.new("RGB", (160, 90), "black")
            self.shown += 1
            x = self.shown * 9 % 150
            image.paste("white", (x, 0, x + 9, 90))
            return image

    model = ScriptedModel([press("Right")] * 5 + [press("Up"), finish()])
    agent = VisionAgent(roku, Scrolling(), model, settings=FAST, sleep=lambda _: None)
    result = agent.achieve("x")
    assert "times in a row" not in model.calls[3].prompt
    assert "You did 'press Right' 4 times in a row" in model.calls[4].prompt
    # A fifth Right is sent back once: the next answer is taken instead.
    assert "has not reached the goal" in model.calls[5].prompt
    assert [turn.action for turn in result.turns][4:] == ["press Up", "done"]


def test_done_on_a_live_goal_is_checked_with_the_tv(tv: SimulatedTV, roku: RokuDevice) -> None:
    """The simulator's apps play on-demand video: the TV says it is not live."""
    launch = {"observation": "", "reasoning": "", "action": "launch", "app": "StreamFlix"}
    agent, model, _ = make_agent(tv, roku, [launch, finish(), press("Play"), finish()])
    result = agent.achieve("a live channel is playing in StreamFlix", max_steps=4)
    assert not result.success
    assert result.message == "goal not reached within 4 turns"
    assert "but that was wrong: the TV reports that nothing is playing" in model.calls[2].prompt
    assert "Not done:" in result.turns[1].note
    assert "the video playing now is not live" in result.turns[3].note


def test_done_on_a_goal_that_is_not_about_live_video_is_taken(
    tv: SimulatedTV, roku: RokuDevice
) -> None:
    launch = {"observation": "", "reasoning": "", "action": "launch", "app": "StreamFlix"}
    agent, _, _ = make_agent(tv, roku, [launch, finish()])
    assert agent.achieve("a video is playing in StreamFlix").success


def test_the_agent_reads_the_log_along(tv: SimulatedTV, roku: RokuDevice) -> None:
    news = iter(["1 new line.\n  player: DRM error", ""])
    model = ScriptedModel([press("Down"), finish()])
    agent = VisionAgent(
        roku,
        SimulatorFrameSource(tv),
        model,
        settings=FAST,
        sleep=lambda _: None,
        new_logs=lambda: next(news),
    )
    agent.achieve("Open Settings")
    assert (
        "debug log since the last turn: 1 new line.\n  player: DRM error" in model.calls[0].prompt
    )
    assert "debug log" not in model.calls[1].prompt
