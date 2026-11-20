from typing import Any

import pytest
from PIL import Image

from tvpilot.agent import AgentAction, AgentSettings, AgentTurn, Verdict, VisionAgent
from tvpilot.agent.actions import parse_reply
from tvpilot.devices import RokuDevice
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
    agent, _, _ = make_agent(tv, roku, [finish("fail", "there is no Bluetooth menu")])
    result = agent.achieve("Turn on Bluetooth")
    assert not result.success
    assert result.message == "agent gave up: there is no Bluetooth menu"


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
