from typing import Any

import pytest

from tvpilot.agent import AgentTurn
from tvpilot.chat import ChatBusyError, ChatSession, RunContext, _validate_action, describe_run
from tvpilot.llm import LLMError, ScriptedModel, Usage
from tvpilot.spec import RunResult, StepResult, StepStatus

JPEG = b"\xff\xd8shot"


def reply(text: str = "ok", **action: Any) -> dict[str, Any]:
    return {"reply": text, "action": action or {"type": "none"}}


def test_answer_with_context() -> None:
    session = ChatSession()
    model = ScriptedModel([reply("The home screen.")])
    run = RunContext("Last run: x", (("the screen when step 2 failed", b"fail"),))
    answer = session.ask(
        model,
        "What is on screen?",
        screenshot=JPEG,
        spec_text="name: t\nsteps:\n  - press: Home\n",
        last_run=run,
        device="sim",
    )
    assert answer.text == "The home screen."
    assert answer.action is None
    assert answer.usage == Usage(100, 20)
    call = model.calls[0]
    assert call.images == (JPEG, b"fail")
    assert "Image 1 is the TV screen right now." in call.prompt
    assert "Image 2 is the screen when step 2 failed." in call.prompt
    assert "- press: Home" in call.prompt
    assert "Last run: x" in call.prompt
    assert call.prompt.endswith("User: What is on screen?")
    assert session.messages == [
        {"role": "user", "text": "What is on screen?"},
        {"role": "assistant", "text": "The home screen.", "action": None},
    ]


def test_history_is_sent_and_trimmed() -> None:
    session = ChatSession()
    model = ScriptedModel([reply(f"answer {n}") for n in range(12)])
    for n in range(12):
        session.ask(model, f"question {n}")
    assert "User: question 10\nAssistant: answer 10" in model.calls[11].prompt
    assert "No screenshot is available." in model.calls[0].prompt
    assert "The editor is empty." in model.calls[0].prompt
    assert len(session.messages) == 20
    session.clear()
    assert session.messages == []


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (
            {"type": "goal", "goal": " Open Settings "},
            {"type": "goal", "goal": "Open Settings", "max_steps": 15},
        ),
        (
            {"type": "goal", "goal": "x", "max_steps": 4},
            {"type": "goal", "goal": "x", "max_steps": 4},
        ),
        ({"type": "press", "keys": ["home", "ok"]}, {"type": "press", "keys": ["Home", "Select"]}),
        ({"type": "launch", "app": " YouTube "}, {"type": "launch", "app": "YouTube"}),
    ],
)
def test_actions_are_normalized(action: dict[str, Any], expected: dict[str, Any]) -> None:
    answer = ChatSession().ask(ScriptedModel([reply(**action)]), "do it")
    assert answer.action == expected


def test_spec_action_is_validated_and_dumped() -> None:
    spec = {"name": "Movie", "steps": [{"press": "Home", "wait": None}, {"assert_screen": "Home"}]}
    answer = ChatSession().ask(ScriptedModel([reply(type="spec", spec=spec)]), "write it")
    assert answer.action is not None
    assert answer.action["type"] == "spec"
    assert answer.action["summary"] == "Movie"
    assert answer.action["yaml"].startswith("name: Movie\nsteps:\n- press: Home\n")


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ({"launch": "Tubi"}, {"type": "launch", "app": "Tubi"}),
        ({"press": "Home"}, {"type": "press", "keys": ["Home"]}),
        ({"press": ["Down", "ok"]}, {"type": "press", "keys": ["Down", "Select"]}),
        (
            {"goal": "Play a live show"},
            {"type": "goal", "goal": "Play a live show", "max_steps": 15},
        ),
    ],
)
def test_shorthand_actions_are_expanded(action: dict[str, Any], expected: dict[str, Any]) -> None:
    """Small local models write {"launch": "Tubi"}: it means the same, and is still checked."""
    answer = ChatSession().ask(ScriptedModel([{"reply": "OK.", "action": action}]), "do it")
    assert answer.action == expected


@pytest.mark.parametrize(
    ("action", "minutes"),
    [
        ({"type": "watch", "frozen_minutes": 30}, 30.0),
        ({"type": "watch", "frozen_minutes": "45"}, 45.0),
        ({"type": "watch", "frozen_minutes": "30 minutes"}, 30.0),
        ({"type": "watch", "frozen_minutes": "30分鐘"}, 30.0),
        ({"watch": 30}, 30.0),
        ({"watch": {"frozen_minutes": 10}}, 10.0),
    ],
)
def test_watch_action(action: dict[str, Any], minutes: float) -> None:
    model = ScriptedModel([{"reply": "I will watch it.", "action": action}])
    answer = ChatSession().ask(model, "畫面超過 30 分鐘沒有變化就回報並抓 log")
    assert answer.action == {"type": "watch", "frozen_minutes": minutes}


@pytest.mark.parametrize("minutes", [0, -5, 5000, True, "soon", "1 hour", None])
def test_watch_action_needs_sensible_minutes(minutes: Any) -> None:
    bad = {"reply": "Watching.", "action": {"type": "watch", "frozen_minutes": minutes}}
    answer = ChatSession().ask(ScriptedModel([bad] * 2), "watch it")
    assert answer.action is None
    assert "frozen_minutes from 1 to 1440" in answer.text


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (
            {"type": "trigger", "name": " Kernel  panic ", "pattern": r"Kernel panic|Oops:"},
            {"type": "trigger", "name": "Kernel panic", "pattern": r"Kernel panic|Oops:"},
        ),
        (
            {"type": "pattern", "name": "Black screen"},
            {"type": "pattern", "name": "Black screen", "keys": []},
        ),
        (
            {"type": "request", "summary": "Record the screen", "detail": "No recorder for video."},
            {"type": "request", "summary": "Record the screen", "detail": "No recorder for video."},
        ),
        (
            {"type": "request", "summary": "Count launches"},
            {"type": "request", "summary": "Count launches", "detail": ""},
        ),
    ],
)
def test_setup_and_request_actions(action: dict[str, Any], expected: dict[str, Any]) -> None:
    answer = ChatSession().ask(ScriptedModel([{"reply": "OK.", "action": action}]), "do it")
    assert answer.action == expected


@pytest.mark.parametrize(
    ("action", "error"),
    [
        (
            {"type": "trigger", "name": "x", "pattern": "(unclosed"},
            "not a valid regular expression",
        ),
        ({"type": "trigger", "name": "x"}, "'pattern': 1 to 300"),
        ({"type": "trigger", "pattern": "x"}, "'name': 1 to 80"),
        ({"type": "pattern", "name": "x" * 81}, "'name': 1 to 80"),
        ({"type": "request", "detail": "why"}, "'summary': 1 to 120"),
    ],
)
def test_setup_actions_are_validated(action: dict[str, Any], error: str) -> None:
    answer = ChatSession().ask(ScriptedModel([{"reply": "OK.", "action": action}] * 2), "do it")
    assert answer.action is None
    assert error in answer.text


def png() -> bytes:
    return b"\xff\xd8fake-jpeg"


def test_attachments_go_to_the_model_and_patterns_use_them() -> None:
    from tvpilot.chat import ChatAttachment  # noqa: PLC0415

    crash = ChatAttachment("a1b2c3d4", "image", "crash.png", (png(),))
    clip = ChatAttachment("e5f6a7b8", "video", "hang.mp4", (png(), png(), png()))
    action = {"type": "pattern", "name": "Crash", "attachment": "a1b2c3d4", "keys": ["play"]}
    model = ScriptedModel([{"reply": "I will watch for it.", "action": action}])
    session = ChatSession()
    answer = session.ask(
        model, "watch for this; pause when it shows", screenshot=png(), attachments=[crash, clip]
    )
    assert answer.action == {
        "type": "pattern",
        "name": "Crash",
        "keys": ["Play"],
        "attachment": "a1b2c3d4",
    }
    call = model.calls[0]
    assert len(call.images) == 5  # the screen, the image, and three frames of the video
    assert 'attached the image "crash.png" (attachment id a1b2c3d4): image 2.' in call.prompt
    assert "(attachment id e5f6a7b8): images 3-5 (frames picked from it)" in call.prompt
    assert session.messages[0]["attachments"] == ["a1b2c3d4", "e5f6a7b8"]


def test_a_pattern_uses_the_only_attachment_when_the_id_is_left_out() -> None:
    from tvpilot.chat import ChatAttachment  # noqa: PLC0415

    only = ChatAttachment("a1b2c3d4", "image", "x.png", (png(),))
    model = ScriptedModel([{"reply": "OK.", "action": {"type": "pattern", "name": "X"}}])
    answer = ChatSession().ask(model, "watch this", attachments=[only])
    assert answer.action is not None
    assert answer.action["attachment"] == "a1b2c3d4"


@pytest.mark.parametrize(
    ("action", "error"),
    [
        ({"type": "pattern", "name": "X", "attachment": "deadbeef"}, "not one the user attached"),
        ({"type": "pattern", "name": "X", "keys": ["PowerOff"]}, "keys not allowed: PowerOff"),
        ({"type": "pattern", "name": "X", "keys": ["Up"] * 6}, "at most 5 keys"),
    ],
)
def test_pattern_actions_are_checked(action: dict[str, Any], error: str) -> None:
    answer = ChatSession().ask(ScriptedModel([{"reply": "OK.", "action": action}] * 2), "watch")
    assert answer.action is None
    assert error in answer.text


SPECS = ["picture_mode.yaml", "launch_app.yaml"]


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (
            {"type": "run", "path": "picture_mode.yaml", "repeat": 10},
            {"type": "run", "path": "picture_mode.yaml", "repeat": 10, "stop_on_failure": False},
        ),
        (
            {"type": "run", "path": "launch_app.yaml", "repeat": "50次", "stop_on_failure": True},
            {"type": "run", "path": "launch_app.yaml", "repeat": 50, "stop_on_failure": True},
        ),
        ({"type": "run", "repeat": 3.0}, {"type": "run", "repeat": 3, "stop_on_failure": False}),
    ],
)
def test_run_action(action: dict[str, Any], expected: dict[str, Any]) -> None:
    model = ScriptedModel([{"reply": "Running it.", "action": action}])
    answer = ChatSession().ask(
        model, "循環測試 10 回", spec_text="name: X\nsteps:\n- press: Home\n", specs=SPECS
    )
    assert answer.action == expected
    assert "Saved specs (for a run action's path): picture_mode.yaml, launch_app.yaml." in (
        model.calls[0].prompt
    )


@pytest.mark.parametrize(
    ("action", "editor", "error"),
    [
        ({"type": "run", "path": "nope.yaml", "repeat": 2}, "", "no saved spec 'nope.yaml'"),
        ({"type": "run", "repeat": 2}, "", "the editor is empty"),
        ({"type": "run", "path": "launch_app.yaml", "repeat": 0}, "", "repeat from 1 to 1000"),
        ({"type": "run", "path": "launch_app.yaml", "repeat": 5000}, "", "repeat from 1 to 1000"),
        ({"type": "run", "path": "launch_app.yaml", "repeat": True}, "", "repeat from 1 to 1000"),
    ],
)
def test_run_action_is_checked(action: dict[str, Any], editor: str, error: str) -> None:
    answer = ChatSession().ask(
        ScriptedModel([{"reply": "OK.", "action": action}] * 2),
        "run",
        spec_text=editor,
        specs=SPECS,
    )
    assert answer.action is None
    assert error in answer.text


def test_shorthand_actions_are_still_validated() -> None:
    model = ScriptedModel([{"reply": "Off.", "action": {"press": "PowerOff"}}] * 2)
    answer = ChatSession().ask(model, "turn it off")
    assert answer.action is None
    assert "keys not allowed: PowerOff" in answer.text


def test_an_action_without_a_type_is_asked_again() -> None:
    model = ScriptedModel(
        [
            {"reply": "Hm.", "action": {"what": "x"}},
            reply("Pressing Home.", type="press", keys=["Home"]),
        ]
    )
    answer = ChatSession().ask(model, "go home")
    assert answer.action == {"type": "press", "keys": ["Home"]}
    assert 'the action needs a "type"' in model.calls[1].prompt


def test_spec_action_can_be_json_in_the_reply_text() -> None:
    spec_text = """I will add this:
```json
{"name": "Home", "steps": [{"press": "Home"}]}
```"""
    model = ScriptedModel([{"reply": spec_text, "action": {"type": "spec", "spec": "{}"}}])
    answer = ChatSession().ask(model, "write it")
    assert answer.action is not None
    assert answer.action["type"] == "spec"
    assert answer.action["yaml"] == "name: Home\nsteps:\n- press: Home\n"


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "goal"},
        {"type": "goal", "goal": "x", "max_steps": 500},
        {"type": "press", "keys": []},
        {"type": "press", "keys": ["PowerOff"]},
        {"type": "press", "keys": ["Teleport"]},
        {"type": "spec", "spec": {"name": "x", "steps": []}},
        {"type": "launch"},
        {"type": "launch", "app": "x" * 101},
        "not an object",
    ],
)
def test_invalid_action_is_retried_then_dropped(bad: Any) -> None:
    model = ScriptedModel([{"reply": "Sure.", "action": bad}] * 2)
    answer = ChatSession().ask(model, "do it")
    assert answer.action is None
    assert "(The proposed action was invalid and was dropped: " in answer.text
    assert "Your previous answer was rejected" in model.calls[1].prompt


def test_invalid_action_then_valid() -> None:
    model = ScriptedModel(
        [reply(type="press", keys=["PowerOff"]), reply(type="press", keys=["Home"])]
    )
    answer = ChatSession().ask(model, "turn it off")
    assert answer.action == {"type": "press", "keys": ["Home"]}
    assert answer.usage.total == 240


def test_unusable_replies_raise() -> None:
    session = ChatSession()
    with pytest.raises(LLMError, match="did not give a usable reply"):
        session.ask(ScriptedModel(["no json", {"answer": "wrong key"}]), "hi")
    assert session.messages == []


def test_missing_action_is_retried_then_used() -> None:
    model = ScriptedModel(
        [
            {"reply": "I will press Home once you confirm."},
            reply("Ready to press Home.", type="press", keys=["Home"]),
        ]
    )
    answer = ChatSession().ask(model, "Press Home")
    assert answer.action == {"type": "press", "keys": ["Home"]}
    assert answer.usage.total == 240
    assert 'reply needs an "actions" list' in model.calls[1].prompt


def test_null_action_is_retried() -> None:
    model = ScriptedModel(
        [
            {"reply": "I will press Home.", "action": None},
            reply("Ready.", type="press", keys=["Home"]),
        ]
    )
    answer = ChatSession().ask(model, "Press Home")
    assert answer.action == {"type": "press", "keys": ["Home"]}
    assert 'reply needs an "actions" list' in model.calls[1].prompt


def test_missing_action_twice_keeps_the_answer() -> None:
    model = ScriptedModel([{"reply": "Hello!"}] * 2)
    answer = ChatSession().ask(model, "hi")
    assert (answer.text, answer.action) == ("Hello!", None)
    assert len(model.calls) == 2


def test_one_question_at_a_time() -> None:
    session = ChatSession()
    session._lock.acquire()
    with pytest.raises(ChatBusyError):
        session.ask(ScriptedModel([reply()]), "hi")


def test_describe_run_with_failure() -> None:
    turn = AgentTurn(1, b"turn", "Home screen", "go right", "press Right", 1.0, Usage())
    result = RunResult(
        "Spec",
        [
            StepResult(1, "press Home", StepStatus.PASSED, screenshot=b"one"),
            StepResult(2, "press Select", StepStatus.PASSED, screenshot=b"two"),
            StepResult(3, "wait 0.3s", StepStatus.PASSED, screenshot=b"three"),
            StepResult(
                4,
                "goal: play",
                StepStatus.FAILED,
                message="gave up",
                turns=(turn,),
                screenshot=b"four",
            ),
            StepResult(5, "press Back", StepStatus.SKIPPED),
        ],
    )
    context = describe_run(result)
    assert 'Last run: "Spec": 3/5 steps passed.' in context.text
    assert "  4. goal: play: failed (gave up)" in context.text
    assert "turn 1: saw: Home screen | thought: go right | did: press Right" in context.text
    assert context.screenshots == (
        ("the screen right after step 2", b"two"),
        ("the screen right after step 3", b"three"),
        ("the screen when step 4 failed", b"turn"),
    )


def test_describe_passing_and_stopped_runs() -> None:
    result = RunResult("Ok", [StepResult(1, "press Home", StepStatus.PASSED, screenshot=b"x")])
    assert describe_run(result).screenshots == ()
    result.stopped = True
    assert "stopped by the user" in describe_run(result).text


def test_steps_action_chains_checked_actions() -> None:
    steps = {
        "type": "steps",
        "actions": [
            {"type": "launch", "app": "Tubi"},
            {"goal": "a live channel is playing"},
            {"type": "watch", "frozen_minutes": "10分鐘"},
        ],
    }
    model = ScriptedModel([{"reply": "好的。", "action": steps}])
    answer = ChatSession().ask(model, "打開Tubi 播放Live節目, 若超過10分鐘都還是同一個畫面就回報")
    assert answer.action == {
        "type": "steps",
        "actions": [
            {"type": "launch", "app": "Tubi"},
            {"type": "goal", "goal": "a live channel is playing", "max_steps": 15},
            {"type": "watch", "frozen_minutes": 10.0},
        ],
    }
    assert "steps" in model.calls[0].system
    assert model.calls[0].json_schema is not None
    assert "actions" in str(model.calls[0].json_schema)


def test_one_step_is_just_that_action() -> None:
    steps = {"type": "steps", "actions": [{"type": "press", "keys": ["Home"]}]}
    answer = ChatSession().ask(ScriptedModel([{"reply": "OK.", "action": steps}]), "home")
    assert answer.action == {"type": "press", "keys": ["Home"]}


@pytest.mark.parametrize(
    ("actions", "error"),
    [
        ([], "a list of 1 to 6 actions"),
        ([{"type": "press", "keys": ["Home"]}] * 7, "a list of 1 to 6 actions"),
        ([{"type": "request", "summary": "x"}], "step 1: steps can be"),
        ([{"type": "steps", "actions": []}], "step 1: steps can be"),
        ([{"type": "launch", "app": "Tubi"}, {"type": "press", "keys": ["Power"]}], "step 2:"),
    ],
)
def test_steps_action_is_checked(actions: list[Any], error: str) -> None:
    bad = {"reply": "OK.", "action": {"type": "steps", "actions": actions}}
    answer = ChatSession().ask(ScriptedModel([bad] * 2), "do it all")
    assert answer.action is None
    assert error in answer.text


def test_actions_list_is_the_reply_format() -> None:
    actions = [{"type": "launch", "app": "Tubi"}, {"type": "watch", "frozen_minutes": 10}]
    model = ScriptedModel([{"reply": "OK.", "actions": actions}])
    answer = ChatSession().ask(model, "open Tubi and watch it")
    assert answer.action == {
        "type": "steps",
        "actions": [{"type": "launch", "app": "Tubi"}, {"type": "watch", "frozen_minutes": 10.0}],
    }
    single = ChatSession().ask(ScriptedModel([{"reply": "OK.", "actions": actions[:1]}]), "open")
    assert single.action == {"type": "launch", "app": "Tubi"}
    none = ChatSession().ask(ScriptedModel([{"reply": "It is Home.", "actions": []}]), "where?")
    assert none.action is None


def test_a_reply_that_drops_numbered_parts_is_asked_again() -> None:
    dropped = {
        "reply": "我將\uff1a1. 開啟Tubi\uff1b2. 播放Live節目\uff1b3. 10分鐘沒變化就回報。",
        "actions": [{"type": "launch", "app": "Tubi"}],
    }
    full = {
        "reply": "好的。",
        "actions": [
            {"type": "launch", "app": "Tubi"},
            {"type": "goal", "goal": "a live channel is playing"},
            {"type": "watch", "frozen_minutes": 10},
        ],
    }
    model = ScriptedModel([dropped, full])
    answer = ChatSession().ask(model, "打開Tubi 播放Live節目, 超過10分鐘同一個畫面就回報")
    assert answer.action is not None
    assert answer.action["type"] == "steps"
    assert len(answer.action["actions"]) == 3
    assert "lists 3 things to do but gives 1 action(s)" in model.calls[1].prompt


def test_numbered_parts_are_not_checked_on_the_last_try() -> None:
    dropped = {"reply": "1. open Tubi 2. play", "actions": [{"type": "launch", "app": "Tubi"}]}
    answer = ChatSession().ask(ScriptedModel([dropped, dropped]), "open Tubi and play")
    assert answer.action == {"type": "launch", "app": "Tubi"}


def test_a_scan_request_answered_without_a_scan_is_asked_again() -> None:
    launch = {"reply": "好的。", "actions": [{"type": "launch", "app": "Netflix"}]}
    picked = {
        "reply": "好的。",
        "actions": [{"type": "press", "keys": ["Select"]}, {"type": "scan", "app": "Netflix"}],
    }
    model = ScriptedModel([launch, picked])
    answer = ChatSession().ask(model, "選第一個user進去建立database")
    assert answer.action == {
        "type": "steps",
        "actions": [{"type": "press", "keys": ["Select"]}, {"type": "scan", "app": "Netflix"}],
    }
    assert 'have no "scan"' in model.calls[1].prompt


def test_a_launch_becomes_a_scan_when_the_model_still_gives_none() -> None:
    launch = {"reply": "好的。", "actions": [{"type": "launch", "app": "Netflix"}]}
    answer = ChatSession().ask(ScriptedModel([launch, launch]), "打開Netflix並掃描建立database")
    assert answer.action == {"type": "scan", "app": "Netflix"}
    plain = ChatSession().ask(ScriptedModel([launch]), "open Netflix")
    assert plain.action == {"type": "launch", "app": "Netflix"}
    borrowed = {
        "reply": "好的。",
        "actions": [{"type": "launch", "app": "Netflix"}, {"type": "scan_menus", "app": "Netflix"}],
    }
    answer = ChatSession().ask(ScriptedModel([borrowed]), "掃描Netflix")
    assert answer.action is not None
    assert answer.action["actions"][1] == {"type": "scan", "app": "Netflix"}
    assert _validate_action({"scan_menus": "Tubi"}) == {"type": "scan", "app": "Tubi"}
    short = {"reply": "好的。", "actions": [{"launch": "Netflix"}]}
    answer = ChatSession().ask(ScriptedModel([short, short]), "掃描Netflix")
    assert answer.action == {"type": "scan", "app": "Netflix"}


def test_the_app_in_front_is_named_to_the_model() -> None:
    model = ScriptedModel([{"reply": "好的。", "actions": [{"type": "scan", "app": "Netflix"}]}])
    ChatSession().ask(model, "建立database", active_app="Netflix")
    assert "The app open on the TV now: Netflix." in model.calls[0].prompt
