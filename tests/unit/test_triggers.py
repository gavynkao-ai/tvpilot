"""Log triggers: the store, the watcher raising issues from log lines, the web API, the CLI."""

import json
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole
from tvpilot.devices.simulator.render import render
from tvpilot.issues import (
    Issue,
    IssueStore,
    IssueWatcher,
    LogTriggerStore,
    PatternStore,
    TriggerError,
    WatchSettings,
)
from tvpilot.issues.triggers import MAX_TRIGGERS
from tvpilot.logs import LineKind, LogLine, LogSession
from tvpilot.video import SimulatorFrameSource
from tvpilot.web import WebState, create_app
from tvpilot.web.issues import Issues

runner = CliRunner()


@pytest.fixture
def triggers(tmp_path: Path) -> LogTriggerStore:
    return LogTriggerStore(tmp_path / "data" / "log_triggers.json")


def test_store_adds_changes_and_deletes(triggers: LogTriggerStore) -> None:
    assert triggers.all() == []
    panic = triggers.add(" Kernel panic ", r"kernel panic|oops")
    triggers.add("GPIO", "mapi_gpio_set")
    assert panic.name == "Kernel panic"
    again = LogTriggerStore(triggers.path)
    assert [t.name for t in again.all()] == ["Kernel panic", "GPIO"]
    off = again.update(panic.id, enabled=False)
    assert [t.name for t in again.enabled()] == ["GPIO"]
    assert again.update(panic.id, name="Panic").enabled is off.enabled
    again.delete(panic.id)
    assert [t.name for t in again.all()] == ["GPIO"]
    with pytest.raises(TriggerError, match="no log trigger"):
        again.delete(panic.id)


def test_store_sees_changes_made_by_another_process(triggers: LogTriggerStore) -> None:
    triggers.add("A", "a")
    assert len(triggers.all()) == 1  # read, then cached
    other = LogTriggerStore(triggers.path)
    other.add("B", "b")
    assert [t.name for t in triggers.all()] == ["A", "B"]


@pytest.mark.parametrize(
    ("name", "pattern", "problem"),
    [(" ", "x", "name"), ("x" * 81, "x", "name"), ("A", "", "pattern"), ("A", "(", "invalid")],
)
def test_store_rejects_bad_triggers(
    triggers: LogTriggerStore, name: str, pattern: str, problem: str
) -> None:
    with pytest.raises(TriggerError, match=problem):
        triggers.add(name, pattern)
    if triggers.all():  # pragma: no cover - nothing should have been saved
        pytest.fail("saved a bad trigger")
    trigger = triggers.add("ok", "ok")
    with pytest.raises(TriggerError, match=problem):
        triggers.update(trigger.id, name=name, pattern=pattern)


def test_store_limit_and_unreadable_file(triggers: LogTriggerStore) -> None:
    for n in range(MAX_TRIGGERS):
        triggers.add(f"t{n}", "x")
    with pytest.raises(TriggerError, match="at most"):
        triggers.add("one more", "x")
    triggers.path.write_text("{", encoding="utf-8")
    with pytest.raises(TriggerError, match="cannot read"):
        triggers.all()


# --- watcher -----------------------------------------------------------------------------------


class FakeLog:
    """The part of a LogSession the watcher reads, with lines added by the test."""

    def __init__(self) -> None:
        self.lines: list[LogLine] = []

    @property
    def next_id(self) -> int:
        return len(self.lines)

    @property
    def first_id(self) -> int:
        return 0

    def lines_since(self, cursor: int, *, timeout: float = 0.0) -> list[LogLine]:
        return self.lines[cursor:]

    def add(self, at: float, text: str, kind: LineKind = LineKind.RX) -> None:
        self.lines.append(LogLine(len(self.lines), at, text, kind, "uart"))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def home() -> Image.Image:
    return render(SimulatedTV().view())


def make_watcher(
    tmp_path: Path, triggers: LogTriggerStore, logs: Sequence[FakeLog], clock: Clock
) -> tuple[IssueWatcher, IssueStore]:
    issues = IssueStore(tmp_path / "issues")
    watcher = IssueWatcher(
        SimulatorFrameSource(SimulatedTV()),
        PatternStore(tmp_path / "patterns"),  # no screen patterns: only the log is watched
        issues,
        logs=lambda: cast(Sequence[LogSession], logs),
        device="192.168.68.57",
        settings=WatchSettings(cooldown=60, log_before=30, log_after=0),
        clock=clock,
        triggers=triggers,
    )
    return watcher, issues


def test_a_log_line_raises_an_issue_with_the_screen(
    tmp_path: Path, triggers: LogTriggerStore, home: Image.Image
) -> None:
    log, clock = FakeLog(), Clock()
    log.add(900.0, "Kernel panic - from before watching")  # old lines are not checked
    triggers.add("Kernel panic", r"kernel panic")
    watcher, issues = make_watcher(tmp_path, triggers, [log], clock)
    assert watcher.check(home) == []

    log.add(990.0, "booting")
    log.add(999.0, "> kernel panic test", LineKind.TX)  # what we typed does not count
    log.add(999.5, "Kernel panic - not syncing: Fatal exception")
    [issue] = watcher.check(home)
    assert (issue.kind, issue.pattern_name) == ("log", "Kernel panic")
    assert issue.device == "192.168.68.57"
    assert issue.trigger == "Kernel panic - not syncing: Fatal exception"
    assert issue.pattern_id.startswith("log:")
    assert issues.file(issue.id, "screen.jpg").read_bytes()[:2] == b"\xff\xd8"
    with pytest.raises(Exception, match=r"no sample\.jpg"):
        issues.file(issue.id, "sample.jpg")
    log_text = issues.file(issue.id, "log.txt").read_text(encoding="utf-8")
    assert "booting" in log_text
    assert "from before watching" not in log_text  # 30 s before
    assert issues.get(issue.id).trigger == issue.trigger  # survives a restart

    # A burst of matching lines is one issue; after the cooldown it can raise again.
    clock.now += 10
    log.add(clock.now, "Kernel panic again")
    assert watcher.check(home) == []
    clock.now += 60
    log.add(clock.now, "kernel PANIC once more")
    assert len(watcher.check(home)) == 1


def test_disabled_triggers_and_new_sessions(
    tmp_path: Path, triggers: LogTriggerStore, home: Image.Image
) -> None:
    first, second, clock = FakeLog(), FakeLog(), Clock()
    sessions = [first]
    trigger = triggers.add("Oops", "oops")
    watcher, _ = make_watcher(tmp_path, triggers, sessions, clock)
    watcher.check(home)
    triggers.update(trigger.id, enabled=False)
    first.add(clock.now, "Oops: 0000")
    assert watcher.check(home) == []
    triggers.update(trigger.id, enabled=True)
    second.add(clock.now, "oops in a log opened later: from before it was seen")
    sessions.append(second)
    assert watcher.check(home) == []  # a session seen for the first time starts from now
    second.add(clock.now, "Oops: 0001")
    assert len(watcher.check(home)) == 1


def test_an_unreadable_trigger_file_is_reported(
    tmp_path: Path, triggers: LogTriggerStore, home: Image.Image
) -> None:
    log, clock = FakeLog(), Clock()
    triggers.add("Oops", "oops")
    watcher, _ = make_watcher(tmp_path, triggers, [log], clock)
    watcher.check(home)
    triggers.path.write_text("not json", encoding="utf-8")
    log.add(clock.now, "Oops")
    assert watcher.check(home) == []
    assert "cannot read" in watcher.error


def test_with_the_simulator_console(tmp_path: Path, tv: SimulatedTV) -> None:
    """End to end: the simulator's console prints a kernel panic on 'crash'."""
    triggers = LogTriggerStore(tmp_path / "log_triggers.json")
    triggers.add("Kernel panic", "kernel panic")
    with LogSession(SimulatorConsole(tv)) as console:
        assert console.wait_connected(5)
        watcher = IssueWatcher(
            SimulatorFrameSource(tv),
            PatternStore(tmp_path / "patterns"),
            IssueStore(tmp_path / "issues"),
            logs=lambda: [console],
            settings=WatchSettings(log_after=0),
            triggers=triggers,
        )
        watcher.check(render(tv.view()))
        console.send("crash")
        deadline = time.monotonic() + 5
        raised: list[Issue] = []
        while not raised and time.monotonic() < deadline:
            raised = watcher.check(render(tv.view()))
            time.sleep(0.02)
    assert [issue.pattern_name for issue in raised] == ["Kernel panic"]
    assert "Kernel panic" in raised[0].trigger


# --- web ---------------------------------------------------------------------------------------


@pytest.fixture
def state(tmp_path: Path, tv: SimulatedTV, roku: RokuDevice) -> Iterator[WebState]:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=SimulatorFrameSource(tv),
        specs_dir=tmp_path,
        model_factory=lambda: None,
        issues=Issues(tmp_path / "data"),
        watch_settings=WatchSettings(interval=0.02, log_after=0),
    )
    yield state
    if state.issues is not None:
        state.issues.close()


def test_web_trigger_api(state: WebState) -> None:
    client = TestClient(create_app(state))
    assert client.get("/api/log-triggers").json() == []
    added = client.post("/api/log-triggers", json={"name": "Panic", "pattern": "panic"}).json()
    assert (added["name"], added["pattern"], added["enabled"]) == ("Panic", "panic", True)
    changed = client.patch(f"/api/log-triggers/{added['id']}", json={"enabled": False}).json()
    assert changed["enabled"] is False
    bad = client.patch(f"/api/log-triggers/{added['id']}", json={"pattern": "("})
    assert bad.status_code == 400
    assert client.patch("/api/log-triggers/nope", json={"enabled": True}).status_code == 404
    assert client.post("/api/log-triggers", json={"name": "x", "pattern": "["}).status_code == 400
    assert client.delete(f"/api/log-triggers/{added['id']}").json() == {"ok": True}
    assert client.delete(f"/api/log-triggers/{added['id']}").status_code == 404

    assert state.issues is not None
    state.issues.triggers.path.write_text("nope", encoding="utf-8")
    assert client.get("/api/log-triggers").status_code == 500
    assert client.post("/api/watch/start").status_code == 500


def test_web_watches_the_log_with_only_a_trigger(state: WebState, tv: SimulatedTV) -> None:
    client = TestClient(create_app(state))
    response = client.post("/api/watch/start")
    assert response.status_code == 400
    assert "log trigger" in response.json()["detail"]

    with LogSession(SimulatorConsole(tv)) as console:
        assert console.wait_connected(5)
        state.logs.adopt(console)
        client.post("/api/log-triggers", json={"name": "Kernel panic", "pattern": "kernel panic"})
        assert client.post("/api/watch/start").json()["running"] is True
        time.sleep(0.1)  # the watcher has seen the session and starts from its end
        console.send("crash")
        deadline = time.monotonic() + 5
        found: list[dict[str, Any]] = []
        while not found and time.monotonic() < deadline:
            found = client.get("/api/issues").json()
            time.sleep(0.05)
        client.post("/api/watch/stop")
        state.logs.close_all()
    [issue] = found
    assert (issue["kind"], issue["pattern_name"]) == ("log", "Kernel panic")
    assert client.get(f"/api/issues/{issue['id']}/screen.jpg").status_code == 200
    text = client.get("/api/events?since=0&follow=false").text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    assert any(e["type"] == "issue" and e["issue"]["kind"] == "log" for e in events)


# --- CLI ---------------------------------------------------------------------------------------


def test_cli_triggers(tmp_path: Path) -> None:
    data = ["--data-dir", str(tmp_path)]
    assert "No log triggers yet" in runner.invoke(cli.app, ["triggers", "list", *data]).output
    result = runner.invoke(cli.app, ["triggers", "add", "Panic", "kernel panic", *data])
    assert result.exit_code == 0, result.output
    trigger_id = result.output.split()[1]
    assert (
        f"{trigger_id}  Panic  /kernel panic/"
        in runner.invoke(cli.app, ["triggers", "list", *data]).output
    )
    assert runner.invoke(cli.app, ["triggers", "add", "Bad", "(", *data]).exit_code == 2
    assert runner.invoke(cli.app, ["triggers", "remove", trigger_id, *data]).exit_code == 0
    assert runner.invoke(cli.app, ["triggers", "remove", trigger_id, *data]).exit_code == 1
    (tmp_path / "log_triggers.json").write_text("x", encoding="utf-8")
    assert runner.invoke(cli.app, ["triggers", "list", *data]).exit_code == 1


def test_cli_watch_with_a_log_trigger(tmp_path: Path) -> None:
    data = ["--data-dir", str(tmp_path)]
    result = runner.invoke(cli.app, ["watch", "-d", "sim", *data])
    assert result.exit_code == 2
    assert "nothing to watch for" in result.output

    runner.invoke(cli.app, ["triggers", "add", "Panic", "kernel panic", *data])
    result = runner.invoke(cli.app, ["watch", "-d", "sim", "--duration", "0.2", *data])
    assert result.exit_code == 0, result.output
    assert "Log triggers need a log" in result.output
    args = ["watch", "-d", "sim", "--log", "sim", "--duration", "0.2", *data]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "Watching for: log /kernel panic/" in result.output
