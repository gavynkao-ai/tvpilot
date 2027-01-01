import json
import re
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from tvpilot.agent import AgentSettings
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorServer
from tvpilot.features import CHAT_ACTIONS, FEATURES, NOT_FOR_CHAT
from tvpilot.llm import ScriptedModel
from tvpilot.spec import load_spec
from tvpilot.video import SimulatorFrameSource
from tvpilot.web import WebState, create_app

FAST_AGENT = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0)
SPEC = (
    "name: Open TubeView\nsteps:\n  - press: Right\n  - press: Select\n  - assert_app: TubeView\n"
)


class Harness:
    def __init__(self, state: WebState, tv: SimulatedTV) -> None:
        self.state = state
        self.tv = tv
        self.client = TestClient(create_app(state))
        self.replies: list[Any] = []
        state.model_factory = self._model

    def _model(self) -> ScriptedModel | None:
        if self.replies is None:
            return None
        self.last_model = ScriptedModel(self.replies)
        return self.last_model

    def events(self, since: int = 0) -> list[dict[str, Any]]:
        response = self.client.get(f"/api/events?since={since}&follow=false")
        return [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]

    def finished(self) -> dict[str, Any]:
        self.state.jobs.wait()
        return [e for e in self.events() if e["type"] == "job_finished"][-1]


@pytest.fixture
def web(tmp_path: Path, tv: SimulatedTV, roku: RokuDevice) -> Harness:
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "open.yaml").write_text(SPEC)
    (specs / "nested").mkdir()
    (specs / "nested" / "b.yml").write_text(SPEC)
    (specs / ".hidden").mkdir()
    (specs / ".hidden" / "x.yaml").write_text(SPEC)
    state = WebState(
        device=roku,
        device_label="sim",
        screen=SimulatorFrameSource(tv),
        specs_dir=specs,
        model_factory=lambda: None,
        describe=tv.describe,
        agent_settings=FAST_AGENT,
        sleep=lambda _: None,
    )
    return Harness(state, tv)


# --- basics -------------------------------------------------------------------------------


def test_index_and_status(web: Harness) -> None:
    page = web.client.get("/")
    assert page.status_code == 200
    assert "TVPilot" in page.text
    assert web.client.get("/static/app.js").status_code == 200
    status = web.client.get("/api/status").json()
    assert status["device"] == "sim"
    assert status["has_screen"] is True
    assert status["job"] is None
    assert status["recording"] is False


def test_screenshot_and_stream(web: Harness) -> None:
    shot = web.client.get("/api/screen.jpg")
    assert shot.headers["content-type"] == "image/jpeg"
    assert shot.content[:2] == b"\xff\xd8"
    stream = web.client.get("/api/stream.mjpg?limit=2")
    assert stream.headers["content-type"].startswith("multipart/x-mixed-replace")
    assert stream.content.count(b"--frame\r\nContent-Type: image/jpeg") == 2


def test_no_screen(web: Harness) -> None:
    web.state.screen = None
    assert web.client.get("/api/screen.jpg").status_code == 404
    assert web.client.get("/api/stream.mjpg?limit=1").status_code == 404


# --- remote ---------------------------------------------------------------------------------


def test_press_and_type(web: Harness) -> None:
    response = web.client.post("/api/press", json={"keys": ["Right", "Right"]})
    assert response.json()["screen"].endswith("Focused: MusicBox.")
    web.client.post("/api/type", json={"text": "hi"})
    assert web.tv.typed_text == "hi"


@pytest.mark.parametrize(
    ("body", "status"),
    [({"keys": ["Teleport"]}, 400), ({"keys": []}, 422), ({"nope": 1}, 422)],
)
def test_press_errors(web: Harness, body: dict[str, Any], status: int) -> None:
    assert web.client.post("/api/press", json=body).status_code == status


def test_unreachable_device(web: Harness) -> None:
    with SimulatorServer() as server:
        address = (server.host, server.port)
    web.state.device = RokuDevice(address[0], port=address[1], timeout=0.5, retry_delays=())
    assert web.client.post("/api/press", json={"keys": ["Up"]}).status_code == 502
    assert web.client.get("/api/apps").status_code == 502


def test_apps_and_launch(web: Harness) -> None:
    names = [app["name"] for app in web.client.get("/api/apps").json()]
    assert names == ["StreamFlix", "TubeView", "MusicBox", "NewsNow"]
    assert web.client.post("/api/launch", json={"app": "news"}).json()["app"] == "NewsNow"
    assert web.tv.active_app is not None
    assert web.client.post("/api/launch", json={"app": "Radio"}).status_code == 502


# --- specs ----------------------------------------------------------------------------------


def test_list_read_save_specs(web: Harness) -> None:
    assert web.client.get("/api/specs").json() == ["nested/b.yml", "open.yaml"]
    assert web.client.get("/api/specs/open.yaml").json()["text"] == SPEC
    saved = web.client.put("/api/specs/new/c.yaml", json={"text": SPEC}).json()
    assert saved == {"ok": True, "path": "new/c.yaml", "steps": 3}
    assert load_spec(web.state.specs_dir / "new" / "c.yaml").name == "Open TubeView"


@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    [
        ("get", "/api/specs/missing.yaml", None, 404),
        ("get", "/api/specs/%2E%2E/outside.yaml", None, 400),
        ("get", "/api/specs/%2E%2E/%2E%2E/etc/passwd.yaml", None, 400),
        ("get", "/api/specs/open.txt", None, 400),
        ("put", "/api/specs/bad.yaml", {"text": "name: x\nsteps: []\n"}, 400),
        ("put", "/api/specs/bad.yaml", {"text": "name: [oops"}, 400),
        ("put", "/api/specs/%2E%2E/%2E%2E/escape.yaml", {"text": SPEC}, 400),
    ],
)
def test_spec_errors(
    web: Harness, method: str, path: str, body: dict[str, str] | None, status: int
) -> None:
    response = web.client.request(method.upper(), path, json=body)
    assert response.status_code == status
    assert not (web.state.specs_dir.parent / "escape.yaml").exists()


# --- runs, goals, and events ------------------------------------------------------------------


def test_run_spec_and_events(web: Harness) -> None:
    job = web.client.post("/api/run", json={"path": "open.yaml"}).json()["job"]
    assert job["kind"] == "run"
    done = web.finished()
    assert done["status"] == "passed"
    assert done["summary"].startswith("3/3 steps passed")
    types = [e["type"] for e in web.events()]
    assert types == ["job_started", "spec", "step", "step", "step", "job_finished"]
    steps = [e["step"] for e in web.events() if e["type"] == "step"]
    assert [s["label"] for s in steps] == ["press Right", "press Select", "assert app is TubeView"]
    report = web.client.get(done["report"])
    assert "Open TubeView" in report.text
    assert web.client.get("/api/reports/99").status_code == 404


def test_run_failure_and_text(web: Harness) -> None:
    text = "name: Wrong\nsteps:\n  - assert_app: MusicBox\n    timeout: 0\n  - press: Home\n"
    web.client.post("/api/run", json={"text": text})
    done = web.finished()
    assert done["status"] == "failed"
    statuses = [e["step"]["status"] for e in web.events() if e["type"] == "step"]
    assert statuses == ["failed", "skipped"]


def test_run_in_rounds(web: Harness) -> None:
    job = web.client.post("/api/run", json={"path": "open.yaml", "repeat": 3}).json()["job"]
    assert job["title"] == "Open TubeView x3"
    done = web.finished()
    assert (done["status"], done["summary"]) == ("passed", "3/3 rounds passed")
    rounds = [e["message"] for e in web.events() if e["type"] == "log"]
    assert rounds == ["Round 1 of 3", "Round 2 of 3", "Round 3 of 3"]
    text = "name: Wrong\nsteps:\n  - assert_app: MusicBox\n    timeout: 0\n"
    web.client.post("/api/run", json={"text": text, "repeat": 4, "stop_on_failure": True})
    failed = web.finished()
    assert failed["status"] == "failed"
    assert failed["summary"].startswith("0/4 rounds passed, first failure in round 1")
    assert web.client.post("/api/run", json={"path": "open.yaml", "repeat": 0}).status_code == 422


@pytest.mark.parametrize(
    ("body", "status"),
    [({}, 400), ({"text": "steps: oops"}, 400), ({"path": "missing.yaml"}, 400)],
)
def test_run_errors(web: Harness, body: dict[str, str], status: int) -> None:
    assert web.client.post("/api/run", json=body).status_code == status


def test_goal_streams_agent_turns(web: Harness) -> None:
    web.replies = [
        {"observation": "home", "reasoning": "r", "action": "press", "keys": ["Right"]},
        {"observation": "TubeView focused", "reasoning": "there", "action": "done"},
    ]
    web.client.post("/api/goal", json={"text": "Focus TubeView", "max_steps": 5})
    done = web.finished()
    assert done["status"] == "passed"
    assert "tokens" in done["summary"]
    turns = [e["turn"] for e in web.events() if e["type"] == "turn"]
    assert [t["action"] for t in turns] == ["press Right", "done"]
    assert turns[0]["image"].startswith("data:image/jpeg;base64,")
    assert web.tv.focus == 1


def test_ai_steps_need_a_model_and_screen(web: Harness) -> None:
    web.replies = None  # type: ignore[assignment]  # no API key configured
    web.client.post("/api/goal", json={"text": "anything"})
    assert "set GEMINI_API_KEY" in web.finished()["message"]
    web.state.screen = None
    web.client.post("/api/goal", json={"text": "anything"})
    assert "need a screen source" in web.finished()["message"]


def test_busy_and_stop(web: Harness) -> None:
    release = threading.Event()
    started = threading.Event()

    def slow_sleep(seconds: float) -> None:
        started.set()
        release.wait(5)

    web.state.sleep = slow_sleep
    text = "name: Slow\nsteps:\n  - wait: 30\n  - press: Right\n  - press: Right\n"
    web.client.post("/api/run", json={"text": text})
    assert started.wait(5)
    assert web.client.get("/api/status").json()["job"]["status"] == "running"
    assert web.client.post("/api/run", json={"text": text}).status_code == 409
    assert web.client.post("/api/press", json={"keys": ["Up"]}).status_code == 409
    assert web.client.post("/api/record/start").status_code == 409
    assert web.client.post("/api/stop").json() == {"stopping": True}
    release.set()
    done = web.finished()
    assert done["status"] == "stopped"
    statuses = [e["step"]["status"] for e in web.events() if e["type"] == "step"]
    assert statuses == ["passed", "skipped", "skipped"]
    assert web.tv.focus == 0
    assert web.client.post("/api/stop").json() == {"stopping": False}


def test_event_cursors(web: Harness) -> None:
    web.client.post("/api/run", json={"path": "open.yaml"})
    web.finished()
    first = web.events()
    resumed = web.client.get(
        "/api/events?follow=false", headers={"Last-Event-ID": str(first[2]["id"])}
    )
    ids = [json.loads(line[6:])["id"] for line in resumed.text.splitlines() if line[:6] == "data: "]
    assert ids == [e["id"] for e in first[3:]]
    # A new subscriber without a cursor replays the latest job from its start.
    replay = web.client.get("/api/events?follow=false").text
    assert replay.count("data: ") == len(first)


# --- recording ------------------------------------------------------------------------------


def test_record_without_ai(web: Harness) -> None:
    web.replies = None  # type: ignore[assignment]
    started = web.client.post("/api/record/start").json()
    assert started["path"].startswith("recordings/")
    assert web.client.get("/api/status").json()["recording"] is True
    assert web.client.post("/api/run", json={"path": "open.yaml"}).status_code == 409
    assert web.client.post("/api/record/start").status_code == 409
    web.client.post("/api/press", json={"keys": ["Right"]})
    web.client.post("/api/type", json={"text": "ok"})
    web.client.post("/api/record/stop", json={"ai": True, "name": "My Session"})
    done = web.finished()
    assert done["status"] == "done"
    assert done["spec_path"] == "my-session.yaml"
    assert "no API key" in done["note"]
    spec = load_spec(web.state.specs_dir / "my-session.yaml")
    assert [s.label() for s in spec.steps] == ["press Right", "type 'ok'"]
    assert web.client.post("/api/record/stop", json={}).status_code == 409


def test_record_with_ai_and_unique_names(web: Harness) -> None:
    reply = {"name": "Open", "steps": [{"press": "Right"}, {"assert_screen": "TubeView focused"}]}
    paths = []
    for _ in range(2):
        web.replies = [reply]
        web.client.post("/api/record/start")
        web.client.post("/api/press", json={"keys": ["Right"]})
        web.client.post("/api/record/stop", json={})
        done = web.finished()
        assert "assert_screen: TubeView focused" in done["spec_text"]
        paths.append(done["spec_path"])
        web.client.post("/api/press", json={"keys": ["Left"]})
    assert paths == ["open-2.yaml", "open-3.yaml"]  # open.yaml already exists


def test_record_generation_uses_the_vision_model(web: Harness) -> None:
    reply = {"name": "Open", "steps": [{"press": "Right"}]}
    built: list[ScriptedModel] = []

    def text_model() -> ScriptedModel:
        raise AssertionError("recording generation must not use the text model")

    def vision_model() -> ScriptedModel:
        model = ScriptedModel([reply])
        built.append(model)
        return model

    web.state.text_model_factory = text_model
    web.state.model_factory = vision_model
    web.client.post("/api/record/start")
    web.client.post("/api/press", json={"keys": ["Right"]})
    web.client.post("/api/record/stop", json={"ai": True})
    assert web.finished()["status"] == "done"
    assert len(built) == 1
    assert built[0].calls[0].images  # keyframes were sent to the vision model


def test_recordings_started_in_the_same_second_get_their_own_folders(web: Harness) -> None:
    folders = []
    for _ in range(2):
        folders.append(web.client.post("/api/record/start").json()["path"])
        web.client.post("/api/record/stop", json={"ai": False})
        web.finished()
    assert folders[0] != folders[1]


def test_record_nothing(web: Harness) -> None:
    web.client.post("/api/record/start")
    web.client.post("/api/record/stop", json={"ai": False})
    assert web.finished()["message"] == "no keys were recorded"


def test_record_generation_error(web: Harness) -> None:
    web.replies = ["{}", "{}"]
    web.client.post("/api/record/start")
    web.client.post("/api/record/stop", json={"style": "goals"})
    assert web.finished()["status"] == "error"


# --- token ----------------------------------------------------------------------------------


def test_token_required_when_exposed(web: Harness) -> None:
    web.state.token = "s3cret"
    client = TestClient(create_app(web.state))
    assert client.get("/api/status").status_code == 401
    assert client.get("/?token=wrong").status_code == 401
    first = client.get("/?token=s3cret")
    assert first.status_code == 200
    assert "httponly" in first.headers["set-cookie"].lower()
    assert client.get("/api/status").status_code == 200  # cookie from now on


# --- chat -----------------------------------------------------------------------------------


def test_chat_round_trip(web: Harness) -> None:
    web.replies = [{"reply": "Home screen.", "action": {"type": "press", "keys": ["Home"]}}]
    answer = web.client.post("/api/chat", json={"message": "Where am I?"}).json()
    assert answer == {
        "reply": "Home screen.",
        "action": {"type": "press", "keys": ["Home"]},
        "confirm": "once",
        "tokens": 120,
    }
    history = web.client.get("/api/chat").json()["messages"]
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert web.client.delete("/api/chat").json() == {"ok": True}
    assert web.client.get("/api/chat").json() == {"messages": []}


def test_chat_spec_diff_uses_normalized_editor_text(web: Harness) -> None:
    spec = {"name": "Open TubeView", "steps": [{"press": "Right"}, {"press": "Select"}]}
    web.replies = [{"reply": "Here.", "action": {"type": "spec", "spec": spec}}]
    answer = web.client.post("/api/chat", json={"message": "trim it", "spec_text": SPEC}).json()
    assert answer["action"]["before"].startswith("name: Open TubeView\nsteps:\n- press: Right")
    web.replies = [{"reply": "Here.", "action": {"type": "spec", "spec": spec}}]
    raw = web.client.post("/api/chat", json={"message": "x", "spec_text": "not: [a spec"}).json()
    assert "before" not in raw["action"]


def test_chat_knows_the_last_run(web: Harness) -> None:
    web.client.post(
        "/api/run", json={"text": "name: Bad\nsteps:\n  - assert_app: MusicBox\n    timeout: 0\n"}
    )
    web.finished()
    assert web.state.last_run is not None
    web.replies = [{"reply": "It failed.", "action": {"type": "none"}}]
    web.client.post("/api/chat", json={"message": "Why?"})
    call = web.last_model.calls[0]
    assert 'Last run: "Bad": 0/1 steps passed.' in call.prompt
    assert "is the screen when step 1 failed." in call.prompt
    assert len(call.images) == 2  # the screen now, and where it failed


def test_chat_uses_the_text_model_without_a_screen(web: Harness) -> None:
    def vision() -> ScriptedModel:
        raise AssertionError("no screenshot, so no vision model")

    text = ScriptedModel(
        [{"reply": "Pressing Home.", "action": {"type": "press", "keys": ["Home"]}}]
    )
    web.state.model_factory = vision
    web.state.text_model_factory = lambda: text
    web.state.screen = None
    answer = web.client.post("/api/chat", json={"message": "Go home"}).json()
    assert answer["action"] == {"type": "press", "keys": ["Home"]}
    assert text.calls[0].images == ()


def test_chat_errors(web: Harness) -> None:
    web.replies = None  # type: ignore[assignment]
    assert web.client.post("/api/chat", json={"message": "hi"}).status_code == 400
    web.replies = ["garbage", "garbage"]
    assert web.client.post("/api/chat", json={"message": "hi"}).status_code == 502
    assert web.client.post("/api/chat", json={"message": ""}).status_code == 422


# --- the features the chat can use ---


def _plain(method: str, path: str) -> tuple[str, str]:
    path = path.replace("/log.txt", "/{name}")  # one of the files of an issue
    return method, re.sub(r"\{[^}]*\}", "{}", path)


def test_every_route_is_known_to_the_chat_or_left_out_on_purpose(web: Harness) -> None:
    listed = [(f.method, f.path) for f in FEATURES] + [*CHAT_ACTIONS, *NOT_FOR_CHAT]
    known = {_plain(*route) for route in listed}
    routes = {
        _plain(method, route.path)
        for route in create_app(web.state).routes
        if isinstance(route, APIRoute) and route.path.startswith("/api")
        for method in route.methods or ()
    }
    assert routes == known
    assert len(known) == len(listed)  # nothing twice


def test_chat_continue_route(web: Harness) -> None:
    results = {"results": [{"status": "passed", "detail": "[]"}]}
    web.replies = [{"reply": "x", "actions": []}]
    assert web.client.post("/api/chat/continue", json=results).status_code == 409
    web.replies = [{"reply": "Looking.", "actions": [{"type": "use", "feature": "list_issues"}]}]
    answer = web.client.post("/api/chat", json={"message": "any issues?"}).json()
    assert answer["confirm"] == "never"
    assert answer["action"]["path"] == "/api/issues"
    web.replies = [{"reply": "None.", "actions": []}]
    answer = web.client.post("/api/chat/continue", json=results).json()
    assert (answer["reply"], answer["action"]) == ("None.", None)


def test_the_chat_reads_the_log_along(web: Harness) -> None:
    web.state.simulator = web.tv
    answer = {"reply": "ok", "actions": []}
    web.replies = [answer]
    web.client.post("/api/chat", json={"message": "hi"})
    assert "No debug log is open." in web.last_model.calls[0].prompt
    keywords = {"keywords": ["simulated"]}
    assert web.client.put("/api/logs/keywords", json=keywords).status_code == 409
    web.client.post("/api/logs", json={"source": "sim"})
    assert web.client.put("/api/logs/keywords", json=keywords).json()["keywords"] == ["simulated"]
    web.tv.fail("simulated crash")
    session = web.state.logs.sessions()[0]
    for _ in range(100):
        if "simulated crash" in session.text():
            break
        session.lines_since(session.next_id, timeout=0.05)
    web.replies = [answer]
    web.client.post("/api/chat", json={"message": "what happened?"})
    prompt = web.last_model.calls[0].prompt
    assert "- id 1: simulator console, connected" in prompt
    assert "Lines with the watched keywords ('simulated'): 1." in prompt
    assert web.client.get("/api/logs/search?text=crash").json()["count"] >= 1
    web.state.simulator = None  # a real TV is connected now: this console is not its log
    assert web.client.get("/api/logs/search?text=crash").status_code == 409
    web.state.logs.close_all()
