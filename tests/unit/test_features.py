"""The chat's list of features: it must match what the web server offers."""

from pathlib import Path
from typing import Any

import pytest

import tvpilot.web
from tvpilot.chat import MAX_ROUNDS_PER_REQUEST, ActionResult, ChatSession
from tvpilot.features import (
    FEATURES,
    PARAMS,
    catalogue,
    checked,
)
from tvpilot.llm import ScriptedModel


def test_every_feature_is_described_and_translated() -> None:
    i18n = (Path(tvpilot.web.__file__).parent / "static" / "i18n.js").read_text(encoding="utf-8")
    text = catalogue()
    for feature in FEATURES:
        assert f"- {feature.name}(" in text
        assert f'"{feature.title}": ' in i18n, feature.title
        assert set(feature.required + feature.optional) <= set(PARAMS)
        if feature.method == "DELETE":
            assert feature.confirm == "always"
        if feature.confirm == "never":
            assert feature.method == "GET"


def test_checked_builds_the_request() -> None:
    action = checked("update_issue", {"id": 3, "status": "closed", "note": None})
    assert action["path"] == "/api/issues/3"
    assert action["method"] == "PATCH"
    assert action["body"] == {"status": "closed"}
    assert checked("read_spec", {"path": "a b/c.yaml"})["path"] == "/api/specs/a%20b/c.yaml"
    assert checked("list_issues", None)["body"] is None
    assert checked("read_issue", '{"id": "3"}') == checked("read_issue", {"id": 3})


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        ("format_disk", {}, "unknown feature"),
        ("read_issue", {}, "needs id"),
        ("read_issue", "id 3", "must be a JSON object"),
        ("list_issues", {"id": "1"}, "does not take id"),
        ("set_camera", {"name": "gain", "value": "high"}, "value must be a integer"),
        ("set_camera", {"name": "gain", "value": True}, "value must be a integer"),
        ("delete_issue", {"id": ".."}, "invalid id"),
        ("read_spec", {"path": "../secret.yaml"}, "invalid path"),
    ],
)
def test_checked_rejects(name: str, args: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        checked(name, args)


def test_a_value_cannot_reach_another_route() -> None:
    assert checked("read_issue", {"id": "1/../2"})["path"] == "/api/issues/1%2F..%2F2"


def _use(feature: str, **args: Any) -> dict[str, Any]:
    return {"type": "use", "feature": feature, "args": args}


def test_the_model_reads_decides_and_reports() -> None:
    session = ChatSession()
    model = ScriptedModel(
        [
            {"reply": "Looking at the issues.", "actions": [_use("list_issues")]},
            {"reply": "Closing it.", "actions": [_use("update_issue", id="1", status="closed")]},
            {"reply": "1. Found issue 1. 2. Closed it.", "actions": []},
        ]
    )
    first = session.ask(model, "Close the open issue")
    assert first.confirm == "never"
    second = session.resume(model, [ActionResult("passed", '[{"id": "1"}]')])
    assert second.confirm == "once"
    assert "User: Close the open issue" in model.calls[1].prompt
    assert '[{"id": "1"}]' in model.calls[1].prompt
    last = session.resume(model, [ActionResult("passed")])
    assert last.action is None
    assert [m["role"] for m in session.messages] == ["user", *["assistant"] * 3]
    with pytest.raises(ValueError, match="no action is waiting"):
        session.resume(model, [ActionResult("passed")])


def test_deleting_is_confirmed_every_time_even_among_steps() -> None:
    actions = [_use("list_issues"), _use("delete_issue", id="1")]
    answer = ChatSession().ask(ScriptedModel([{"reply": "ok", "actions": actions}]), "x")
    assert answer.confirm == "always"


def test_rounds_are_limited() -> None:
    session = ChatSession()
    step = {"reply": "again", "actions": [_use("status")]}
    model = ScriptedModel([step] * (MAX_ROUNDS_PER_REQUEST + 1))
    answer = session.ask(model, "x")
    for _ in range(MAX_ROUNDS_PER_REQUEST):
        assert answer.action is not None
        answer = session.resume(model, [ActionResult("passed", "y" * 50_000)])
    assert answer.action is None
    assert "No more actions are possible" in model.calls[-1].prompt
    assert len(model.calls[-1].prompt) < 40_000
