"""Issue detection: signatures, patterns, issues, the watcher, its web API, and its commands."""

import io
import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageEnhance
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.cli import app
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole, SimulatorServer
from tvpilot.devices.simulator.render import render
from tvpilot.issues import (
    FeatureError,
    Issue,
    IssueError,
    IssueStore,
    IssueWatcher,
    PatternError,
    PatternStore,
    WatchSettings,
    default_data_dir,
    signature,
    similarity,
)
from tvpilot.llm import ScriptedModel
from tvpilot.logs import LogSession
from tvpilot.video import SimulatorFrameSource
from tvpilot.web import WebState, create_app
from tvpilot.web.attachments import Attachments
from tvpilot.web.issues import Issues

runner = CliRunner()


def screen_of(tv: SimulatedTV) -> Image.Image:
    return render(tv.view())


@pytest.fixture
def crash_screen() -> Image.Image:
    tv = SimulatedTV()
    tv.fail("decoder hang")
    return screen_of(tv)


@pytest.fixture
def home_screen() -> Image.Image:
    return screen_of(SimulatedTV())


def write_video(path: Path, images: list[Image.Image], fps: float = 8.0) -> Path:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), fps, (320, 180))
    for image in images:
        frame = np.asarray(image.convert("RGB").resize((320, 180)))
        writer.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
    writer.release()
    return path


# --- signatures --------------------------------------------------------------------------------


def test_similarity(crash_screen: Image.Image, home_screen: Image.Image) -> None:
    crash = signature(crash_screen)
    assert similarity(crash, crash) == pytest.approx(1.0)
    darker = signature(ImageEnhance.Brightness(crash_screen).enhance(0.7))
    assert similarity(crash, darker) > 0.95
    smaller = signature(crash_screen.resize((480, 270)))
    assert similarity(crash, smaller) > 0.95
    assert similarity(crash, signature(home_screen)) < 0.3


def test_flat_screens(home_screen: Image.Image) -> None:
    black = signature(Image.new("RGB", (64, 36), (0, 0, 0)))
    almost = signature(Image.new("RGB", (64, 36), (6, 6, 6)))
    gray = signature(Image.new("RGB", (64, 36), (128, 128, 128)))
    assert similarity(black, almost) > 0.95
    assert similarity(black, gray) < 0.9
    assert similarity(black, signature(home_screen)) < 0.3


def test_without_opencv(monkeypatch: pytest.MonkeyPatch, home_screen: Image.Image) -> None:
    monkeypatch.setitem(sys.modules, "cv2", None)
    with pytest.raises(FeatureError, match=r"tvpilot\[capture\]"):
        signature(home_screen)


# --- patterns ----------------------------------------------------------------------------------


def test_pattern_from_images_survives_a_restart(
    tmp_path: Path, crash_screen: Image.Image, home_screen: Image.Image
) -> None:
    store = PatternStore(tmp_path)
    pattern = store.add_images("  Crash ", [crash_screen], source="screen")
    assert (pattern.name, pattern.frames, pattern.source) == ("Crash", ("frame-01.jpg",), "screen")
    reloaded = PatternStore(tmp_path)
    assert reloaded.all() == [pattern]
    [match] = reloaded.best_matches(signature(crash_screen))
    assert match.score > 0.95
    assert match.frame == "frame-01.jpg"
    assert reloaded.best_matches(signature(home_screen))[0].score < 0.3


def test_pattern_from_a_video_keeps_distinct_frames(
    tmp_path: Path, crash_screen: Image.Image, home_screen: Image.Image
) -> None:
    video = write_video(tmp_path / "bug.avi", [home_screen] * 6 + [crash_screen] * 10)
    pattern = PatternStore(tmp_path / "patterns").add_file("Bug", video)
    assert len(pattern.frames) == 2
    assert pattern.source == "bug.avi"


def test_pattern_from_an_image_file(tmp_path: Path, crash_screen: Image.Image) -> None:
    crash_screen.save(tmp_path / "crash.png")
    store = PatternStore(tmp_path / "patterns")
    assert store.add_file("Crash", tmp_path / "crash.png").frames == ("frame-01.jpg",)
    (tmp_path / "broken.png").write_bytes(b"not an image")
    with pytest.raises(PatternError, match="cannot read image"):
        store.add_file("Broken", tmp_path / "broken.png")
    (tmp_path / "notes.mp4").write_bytes(b"not a video")
    with pytest.raises(PatternError, match="not a video"):
        store.add_file("Broken", tmp_path / "notes.mp4")


def test_long_videos_are_thinned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tvpilot.issues import patterns  # noqa: PLC0415

    monkeypatch.setattr(patterns, "MAX_FRAMES", 3)
    frames = [Image.new("RGB", (64, 36), (n * 40, 255 - n * 40, (n * 90) % 256)) for n in range(6)]
    video = write_video(tmp_path / "many.avi", [f for f in frames for _ in range(4)])
    assert len(patterns.distinct_frames(video)) == 3


def test_pattern_changes(
    tmp_path: Path, crash_screen: Image.Image, home_screen: Image.Image
) -> None:
    store = PatternStore(tmp_path)
    pattern = store.add_images("Crash", [crash_screen, home_screen])
    changed = store.update(
        pattern.id, name="Decoder crash", threshold=0.8, min_hits=3, enabled=False
    )
    assert (changed.name, changed.threshold, changed.min_hits, changed.enabled) == (
        "Decoder crash",
        0.8,
        3,
        False,
    )
    assert store.best_matches(signature(crash_screen)) == []  # disabled
    assert store.update(pattern.id, name="  ").name == "Decoder crash"
    one = store.remove_frame(pattern.id, "frame-02.jpg")
    assert one.frames == ("frame-01.jpg",)
    assert not (tmp_path / pattern.id / "frame-02.jpg").exists()
    with pytest.raises(PatternError, match="at least one frame"):
        store.remove_frame(pattern.id, "frame-01.jpg")
    with pytest.raises(PatternError, match="no frame"):
        store.frame_path(pattern.id, "frame-09.jpg")
    store.delete(pattern.id)
    assert store.all() == []
    assert not (tmp_path / pattern.id).exists()
    with pytest.raises(PatternError, match="no pattern"):
        store.get(pattern.id)
    with pytest.raises(PatternError):
        store.add_images("Empty", [])


def test_damaged_patterns_are_skipped(tmp_path: Path, crash_screen: Image.Image) -> None:
    store = PatternStore(tmp_path)
    good = store.add_images("Good", [crash_screen])
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "pattern.json").write_text("{not json")
    assert [p.id for p in PatternStore(tmp_path).all()] == [good.id]


def test_patterns_load_without_opencv(
    tmp_path: Path, crash_screen: Image.Image, monkeypatch: pytest.MonkeyPatch
) -> None:
    PatternStore(tmp_path).add_images("Crash", [crash_screen])
    monkeypatch.setitem(sys.modules, "cv2", None)
    store = PatternStore(tmp_path)
    assert [p.name for p in store.all()] == ["Crash"]  # listed, but nothing to match with


# --- issues ------------------------------------------------------------------------------------


def make_issue(store: IssueStore, name: str = "Crash") -> Issue:
    return store.create(
        pattern_id="p1",
        pattern_name=name,
        score=0.97654,
        device="sim",
        screen=b"screen",
        sample=b"sample",
        log="[00:00:01.000] boot\n",
        log_lines=1,
    )


def test_issue_store(tmp_path: Path) -> None:
    store = IssueStore(tmp_path)
    assert store.all() == []
    first, second = make_issue(store), make_issue(store, "Black screen")
    assert (first.id, first.number, first.score) == ("0001", 1, 0.977)
    assert [issue.number for issue in store.all()] == [2, 1]
    assert store.file(second.id, "screen.jpg").read_bytes() == b"screen"
    updated = store.append_log(first.id, "[00:00:02.000] panic\n", 1)
    assert updated.log_lines == 2
    assert "panic" in store.file(first.id, "log.txt").read_text()
    closed = store.update(first.id, status="closed", note="known bug")
    assert (closed.status, closed.note) == ("closed", "known bug")
    assert store.get(first.id) == closed
    store.delete(second.id)
    assert [issue.id for issue in store.all()] == ["0001"]
    assert make_issue(store).number == 2


@pytest.mark.parametrize("bad", ["../etc", "x", "0009"])
def test_issue_store_rejects_bad_ids(tmp_path: Path, bad: str) -> None:
    store = IssueStore(tmp_path)
    with pytest.raises(IssueError):
        store.get(bad)
    with pytest.raises(IssueError):
        store.delete(bad)
    with pytest.raises(IssueError):
        store.update(bad, status="closed")
    with pytest.raises(IssueError):
        store.append_log(bad, "x", 1)


def test_issue_files(tmp_path: Path) -> None:
    store = IssueStore(tmp_path)
    issue = make_issue(store)
    with pytest.raises(IssueError, match="no file"):
        store.file(issue.id, "issue.json")
    (tmp_path / issue.id / "sample.jpg").unlink()
    with pytest.raises(IssueError, match=r"has no sample\.jpg"):
        store.file(issue.id, "sample.jpg")


def test_default_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TVPILOT_DATA_DIR", str(tmp_path))
    assert default_data_dir() == tmp_path
    monkeypatch.delenv("TVPILOT_DATA_DIR")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", "/xdg")
    assert default_data_dir() == Path("/xdg/tvpilot")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_data_dir() == tmp_path / "tvpilot"


# --- watcher -----------------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def stores(tmp_path: Path, crash_screen: Image.Image) -> tuple[PatternStore, IssueStore]:
    patterns = PatternStore(tmp_path / "patterns")
    patterns.add_images("Crash", [crash_screen])
    return patterns, IssueStore(tmp_path / "issues")


def test_watcher_needs_consecutive_hits_and_rests(
    stores: tuple[PatternStore, IssueStore],
    crash_screen: Image.Image,
    home_screen: Image.Image,
    tv: SimulatedTV,
) -> None:
    patterns, issues = stores
    clock = Clock()
    raised: list[Issue] = []
    watcher = IssueWatcher(
        SimulatorFrameSource(tv),
        patterns,
        issues,
        device="sim",
        on_issue=raised.append,
        settings=WatchSettings(cooldown=60, log_after=0),
        clock=clock,
    )
    assert watcher.check(crash_screen) == []  # one frame is not enough (min_hits 2)
    assert watcher.check(home_screen) == []  # and the count starts over
    assert watcher.check(crash_screen) == []
    [issue] = watcher.check(crash_screen)
    assert raised == [issue]
    assert (issue.pattern_name, issue.device, issue.score >= 0.95) == ("Crash", "sim", True)
    pattern_id = patterns.all()[0].id
    assert watcher.scores[pattern_id] >= 0.95
    assert issues.file(issue.id, "sample.jpg").read_bytes() == (
        patterns.frame_path(pattern_id, "frame-01.jpg").read_bytes()
    )
    clock.now += 10
    watcher.check(home_screen)  # it went away...
    clock.now += 10
    assert watcher.check(crash_screen) + watcher.check(crash_screen) == []  # ...back too soon
    watcher.check(home_screen)
    clock.now += 41
    watcher.check(crash_screen)
    assert len(watcher.check(crash_screen)) == 1  # a new crash, a minute later
    clock.now += 300
    assert watcher.check(crash_screen) == []  # still the same crash on screen


def test_watcher_keeps_the_log_around_the_issue(
    stores: tuple[PatternStore, IssueStore], tv: SimulatedTV
) -> None:
    patterns, issues = stores
    with LogSession(SimulatorConsole(tv), name="uart") as console:
        console.wait_connected(5)
        watcher = IssueWatcher(
            SimulatorFrameSource(tv),
            patterns,
            issues,
            logs=lambda: [console],
            settings=WatchSettings(log_after=0.3),
        )
        cursor = console.next_id
        console.send("crash")
        deadline = time.monotonic() + 5
        while not any("Kernel panic" in line.text for line in console.lines_since(cursor)):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        screen = SimulatorFrameSource(tv).capture()
        watcher.check(screen)
        [issue] = watcher.check(screen)
        log = issues.file(issue.id, "log.txt").read_text()
        assert "[uart] > crash" in log
        assert "Kernel panic - not syncing" in log
        tv.press("Home")  # printed after the issue: added a moment later
        deadline = time.monotonic() + 5
        while "input: key Home" not in issues.file(issue.id, "log.txt").read_text():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert issues.get(issue.id).log_lines > issue.log_lines


def test_pattern_reaction_keys_are_checked(tmp_path: Path, crash_screen: Image.Image) -> None:
    patterns = PatternStore(tmp_path / "patterns")
    pattern = patterns.add_images("Crash", [crash_screen], keys=["play", "Back"])
    assert pattern.keys == ("Play", "Back")
    assert PatternStore(tmp_path / "patterns").get(pattern.id).keys == ("Play", "Back")  # on disk
    with pytest.raises(PatternError, match="keys not allowed: PowerOff"):
        patterns.add_images("Off", [crash_screen], keys=["PowerOff"])
    with pytest.raises(PatternError, match="unknown remote key"):
        patterns.update(pattern.id, keys=["Teleport"])
    with pytest.raises(PatternError, match="at most 5 keys"):
        patterns.update(pattern.id, keys=["Up"] * 6)
    assert patterns.update(pattern.id, keys=[]).keys == ()
    # A hand-edited file that names a forbidden key presses nothing.
    file = tmp_path / "patterns" / pattern.id / "pattern.json"
    data = json.loads(file.read_text())
    data["keys"] = ["InputHDMI1"]
    file.write_text(json.dumps(data))
    assert PatternStore(tmp_path / "patterns").get(pattern.id).keys == ()


def test_watcher_presses_a_patterns_keys_when_it_is_seen(
    tmp_path: Path, crash_screen: Image.Image, tv: SimulatedTV
) -> None:
    patterns = PatternStore(tmp_path / "patterns")
    patterns.add_images("Crash", [crash_screen], keys=["Play"])
    pressed: list[str] = []
    errors: list[str] = []
    watcher = IssueWatcher(
        SimulatorFrameSource(tv),
        patterns,
        IssueStore(tmp_path / "issues"),
        press=pressed.append,
        on_error=errors.append,
        settings=WatchSettings(log_after=0),
    )
    watcher.check(crash_screen)
    [issue] = watcher.check(crash_screen)
    assert pressed == ["Play"]
    assert issue.pressed == ["Play"]

    def broken(key: str) -> None:
        raise OSError("the TV did not answer")

    other = IssueWatcher(
        SimulatorFrameSource(tv),
        patterns,
        IssueStore(tmp_path / "issues2"),
        press=broken,
        on_error=errors.append,
        settings=WatchSettings(log_after=0),
    )
    other.check(crash_screen)
    [kept] = other.check(crash_screen)  # still an issue, with nothing pressed
    assert kept.pressed == []
    assert errors == ["could not press Play: the TV did not answer"]


def test_watcher_reports_a_frozen_screen_once_per_still_period(
    tmp_path: Path, crash_screen: Image.Image, home_screen: Image.Image, tv: SimulatedTV
) -> None:
    issues = IssueStore(tmp_path / "issues")
    clock = Clock()
    watcher = IssueWatcher(
        SimulatorFrameSource(tv),
        PatternStore(tmp_path / "patterns"),  # no patterns: only the frozen check
        issues,
        settings=WatchSettings(frozen_after=1800, log_after=0),
        clock=clock,
    )
    assert watcher.check(home_screen) == []
    clock.now += 1799
    assert watcher.check(home_screen) == []
    assert watcher.still_for == 1799
    clock.now += 1
    [issue] = watcher.check(home_screen)
    assert (issue.kind, issue.pattern_id, issue.pattern_name) == (
        "frozen",
        "frozen",
        "Screen unchanged for 30 min",
    )
    assert issues.file(issue.id, "screen.jpg").is_file()
    clock.now += 3600
    assert watcher.check(home_screen) == []  # the same still period: one issue
    assert watcher.check(crash_screen) == []  # it changed...
    clock.now += 1800
    assert len(watcher.check(crash_screen)) == 1  # ...and froze again


def test_a_changing_screen_is_not_frozen(
    tmp_path: Path, crash_screen: Image.Image, home_screen: Image.Image, tv: SimulatedTV
) -> None:
    clock = Clock()
    watcher = IssueWatcher(
        SimulatorFrameSource(tv),
        PatternStore(tmp_path / "patterns"),
        IssueStore(tmp_path / "issues"),
        settings=WatchSettings(frozen_after=60, log_after=0),
        clock=clock,
    )
    for n in range(20):  # a minute and a half of video
        clock.now += 5
        assert watcher.check(crash_screen if n % 2 else home_screen) == []
    off = IssueWatcher(
        SimulatorFrameSource(tv),
        PatternStore(tmp_path / "patterns"),
        IssueStore(tmp_path / "issues"),
        clock=clock,
    )
    off.check(home_screen)
    clock.now += 99999
    assert off.check(home_screen) == []  # frozen_after is off by default
    assert off.still_for == 0


def test_frozen_issue_keeps_the_log_from_when_the_screen_stopped(
    tmp_path: Path, tv: SimulatedTV
) -> None:
    issues = IssueStore(tmp_path / "issues")
    with LogSession(SimulatorConsole(tv), name="uart") as console:
        console.wait_connected(5)
        watcher = IssueWatcher(
            SimulatorFrameSource(tv),
            PatternStore(tmp_path / "patterns"),
            issues,
            logs=lambda: [console],
            settings=WatchSettings(frozen_after=0.3, log_before=5, log_after=0),
        )
        cursor = console.next_id
        tv.press("Home")  # logged, then the screen stays still
        deadline = time.monotonic() + 5
        while not any("input: key Home" in line.text for line in console.lines_since(cursor)):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        screen = SimulatorFrameSource(tv).capture()
        raised: list[Issue] = []
        while not raised:
            assert time.monotonic() < deadline
            raised = watcher.check(screen)
            time.sleep(0.05)
        assert "input: key Home" in issues.file(raised[0].id, "log.txt").read_text()


def test_watcher_thread(stores: tuple[PatternStore, IssueStore], tv: SimulatedTV) -> None:
    patterns, issues = stores
    raised: list[Issue] = []
    errors: list[str] = []
    watcher = IssueWatcher(
        SimulatorFrameSource(tv),
        patterns,
        issues,
        on_issue=raised.append,
        on_error=errors.append,
        settings=WatchSettings(interval=0.02, log_after=0),
    )
    watcher.start()
    watcher.start()  # already running: no second thread
    assert watcher.running
    tv.fail("hang")
    deadline = time.monotonic() + 5
    while not raised:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    watcher.stop()
    assert not watcher.running
    assert errors == []


def test_watcher_reports_screen_errors_and_missing_opencv(
    stores: tuple[PatternStore, IssueStore], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tvpilot.video import FrameError  # noqa: PLC0415

    class Broken:
        def capture(self) -> Image.Image:
            raise FrameError("capture card unplugged")

    patterns, issues = stores
    errors: list[str] = []
    watcher = IssueWatcher(
        Broken(), patterns, issues, on_error=errors.append, settings=WatchSettings(interval=0.01)
    )
    watcher.start()
    deadline = time.monotonic() + 5
    while not errors:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    watcher.stop()
    assert errors == ["capture card unplugged"]  # reported once, not on every check
    assert watcher.error == "capture card unplugged"

    monkeypatch.setitem(sys.modules, "cv2", None)
    errors.clear()
    watcher = IssueWatcher(
        SimulatorFrameSource(SimulatedTV()), patterns, issues, on_error=errors.append
    )
    watcher.start()
    deadline = time.monotonic() + 5
    while watcher.running:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert "OpenCV" in errors[0]


# --- simulator ---------------------------------------------------------------------------------


def test_simulator_error_screen() -> None:
    tv = SimulatedTV()
    lines: list[str] = []
    tv.add_console_listener(lines.append)
    tv.fail("decoder hang")
    assert tv.describe() == "System error screen: decoder hang."
    assert tv.snapshot()["error"] == "decoder hang"
    tv.press("Right")  # ignored while the error shows
    assert tv.error == "decoder hang"
    tv.press("Home")
    assert tv.error is None
    assert tv.describe().startswith("Home screen.")
    assert lines[0] == "Kernel panic - not syncing: decoder hang"
    assert "system: recovered" in lines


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
        attachments=Attachments(tmp_path / "data" / "attachments"),
    )
    yield state
    if state.issues is not None:
        state.issues.close()


@pytest.fixture
def client(state: WebState) -> TestClient:
    return TestClient(create_app(state))


def events(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/events?since=0&follow=false")
    return [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def upload(client: TestClient, data: bytes, filename: str, name: str = "Crash") -> Any:
    return client.post(
        "/api/patterns",
        params={"name": name, "filename": filename},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )


def test_upload_patterns(client: TestClient, tmp_path: Path, crash_screen: Image.Image) -> None:
    crash_screen.save(tmp_path / "crash.png")
    image = upload(client, (tmp_path / "crash.png").read_bytes(), "crash.png")
    assert image.status_code == 200, image.text
    assert image.json()["source"] == "crash.png"
    video = write_video(tmp_path / "bug.avi", [crash_screen] * 8)
    clip = upload(client, video.read_bytes(), "bug.avi", "From video")
    assert clip.json()["frames"] == ["frame-01.jpg"]
    assert [p["name"] for p in client.get("/api/patterns").json()] == ["Crash", "From video"]
    pattern_id = image.json()["id"]
    frame = client.get(f"/api/patterns/{pattern_id}/frames/frame-01.jpg")
    assert frame.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/patterns/{pattern_id}/frames/nope.jpg").status_code == 404


@pytest.mark.parametrize(
    ("data", "filename", "status", "message"),
    [
        (b"x", "notes.txt", 400, "upload a video or an image"),
        (b"", "bug.mp4", 400, "empty"),
        (b"garbage", "bug.mp4", 400, "not a video"),
    ],
)
def test_upload_errors(
    client: TestClient, data: bytes, filename: str, status: int, message: str
) -> None:
    response = upload(client, data, filename)
    assert response.status_code == status
    assert message in response.json()["detail"]
    assert client.get("/api/patterns").json() == []


def test_change_and_delete_patterns(client: TestClient, tv: SimulatedTV) -> None:
    created = client.post("/api/patterns/from-screen", json={"name": "Home"}).json()
    assert created["source"] == "screen"
    pid = created["id"]
    changed = client.patch(f"/api/patterns/{pid}", json={"threshold": 0.8, "enabled": False})
    assert (changed.json()["threshold"], changed.json()["enabled"]) == (0.8, False)
    assert client.patch(f"/api/patterns/{pid}", json={"threshold": 2}).status_code == 422
    last_frame = client.delete(f"/api/patterns/{pid}/frames/frame-01.jpg")
    assert last_frame.status_code == 400
    assert client.delete(f"/api/patterns/{pid}").json() == {"ok": True}
    assert client.delete(f"/api/patterns/{pid}").status_code == 404
    assert client.patch(f"/api/patterns/{pid}", json={"name": "x"}).status_code == 404


def test_web_watch_reports_a_frozen_screen(
    client: TestClient, state: WebState, tmp_path: Path
) -> None:
    assert client.get("/api/watch").json()["frozen_minutes"] == 0
    assert client.put("/api/watch/settings", json={"frozen_minutes": -1}).status_code == 422
    assert client.put("/api/watch/settings", json={"frozen_minutes": 2000}).status_code == 422
    status = client.put("/api/watch/settings", json={"frozen_minutes": 0.005}).json()  # 0.3 s
    assert status["frozen_minutes"] == 0.005
    assert Issues(tmp_path / "data").frozen_minutes == 0.005  # remembered in the data dir
    assert client.post("/api/watch/start").json()["running"] is True  # no pattern needed
    deadline = time.monotonic() + 5
    while not client.get("/api/issues").json():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    [issue] = client.get("/api/issues").json()
    assert (issue["kind"], issue["pattern_id"]) == ("frozen", "frozen")
    assert client.get("/api/watch").json()["still_seconds"] >= 0
    # A change applies to the running watcher at once.
    client.put("/api/watch/settings", json={"frozen_minutes": 30})
    assert state.issues is not None
    assert state.issues.watcher is not None
    assert state.issues.watcher.settings.frozen_after == 1800
    client.post("/api/watch/stop")


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_chat_attachment_becomes_a_pattern_that_presses_keys(
    client: TestClient,
    state: WebState,
    tv: SimulatedTV,
    crash_screen: Image.Image,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = client.post("/api/chat/attachments?filename=x.txt", content=b"hello")
    assert bad.status_code == 400
    uploaded = client.post(
        "/api/chat/attachments?filename=crash.png", content=png_bytes(crash_screen)
    ).json()
    assert (uploaded["kind"], uploaded["name"], uploaded["frames"]) == ("image", "crash.png", 1)
    attachment = uploaded["id"]
    preview = client.get(f"/api/chat/attachments/{attachment}/preview.jpg")
    assert preview.headers["content-type"] == "image/jpeg"
    assert client.get("/api/chat/attachments/../../x/preview.jpg").status_code == 404

    # The chat sees the attachment and proposes watching for it.
    action = {"type": "pattern", "name": "Crash", "attachment": attachment, "keys": ["Play"]}
    model = ScriptedModel([{"reply": "I will watch for it.", "action": action}])
    state.model_factory = lambda: model
    answer = client.post(
        "/api/chat", json={"message": "watch this, pause it", "attachments": [attachment]}
    ).json()
    assert answer["action"] == {**action, "keys": ["Play"]}
    assert len(model.calls[0].images) == 2  # the screen and the attachment
    unknown = client.post("/api/chat", json={"message": "x", "attachments": ["deadbeef"]})
    assert unknown.status_code == 400

    # Confirming it adds the pattern and starts watching; when the crash shows, Play is pressed.
    pressed: list[str] = []
    monkeypatch.setattr(state.device, "press", pressed.append)
    made = client.post(
        "/api/patterns/from-attachment",
        json={"attachment": attachment, "name": "Crash", "keys": ["Play"]},
    ).json()
    assert (made["name"], made["keys"], made["source"]) == ("Crash", ["Play"], "crash.png")
    assert client.get("/api/watch").json()["running"] is True
    tv.fail("decoder hang")
    deadline = time.monotonic() + 5
    while not client.get("/api/issues").json():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    [issue] = client.get("/api/issues").json()
    assert issue["pressed"] == ["Play"]
    assert pressed == ["Play"]
    client.post("/api/watch/stop")
    forbidden = client.post(
        "/api/patterns/from-attachment",
        json={"attachment": attachment, "name": "Off", "keys": ["PowerOff"], "watch": False},
    )
    assert forbidden.status_code == 400
    assert (
        client.patch(f"/api/patterns/{made['id']}", json={"keys": ["Teleport"]}).status_code == 400
    )


def test_watch_and_issue_lifecycle(client: TestClient, state: WebState, tv: SimulatedTV) -> None:
    assert client.post("/api/watch/start").status_code == 400  # no patterns yet
    tv.fail("decoder hang")
    client.post("/api/patterns/from-screen", json={"name": "Decoder crash"})
    tv.press("Home")
    status = client.post("/api/watch/start").json()
    assert status["running"] is True
    assert status["data_dir"].endswith("data")
    tv.fail("decoder hang")
    deadline = time.monotonic() + 5
    while not client.get("/api/issues").json():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    scores = client.get("/api/watch").json()["scores"]
    assert max(scores.values()) > 0.95
    assert client.post("/api/watch/stop").json()["running"] is False

    [issue] = client.get("/api/issues").json()
    assert (issue["pattern_name"], issue["status"]) == ("Decoder crash", "open")
    feed = events(client)
    assert {"type": "watch", "running": True} in [
        {k: v for k, v in e.items() if k != "id"} for e in feed
    ]
    assert [e["issue"]["id"] for e in feed if e["type"] == "issue"] == [issue["id"]]

    iid = issue["id"]
    assert client.get(f"/api/issues/{iid}").json() == issue
    assert client.get(f"/api/issues/{iid}/screen.jpg").headers["content-type"] == "image/jpeg"
    log = client.get(f"/api/issues/{iid}/log.txt")
    assert log.headers["content-type"].startswith("text/plain")
    assert client.get(f"/api/issues/{iid}/issue.json").status_code == 404
    closed = client.patch(f"/api/issues/{iid}", json={"status": "closed", "note": "fixed"})
    assert (closed.json()["status"], closed.json()["note"]) == ("closed", "fixed")
    assert client.patch(f"/api/issues/{iid}", json={"status": "maybe"}).status_code == 422
    assert client.delete(f"/api/issues/{iid}").json() == {"ok": True}
    assert client.get(f"/api/issues/{iid}").status_code == 404
    assert client.delete(f"/api/issues/{iid}").status_code == 404
    assert client.patch(f"/api/issues/{iid}", json={"note": "x"}).status_code == 404


def test_issue_detection_off(client: TestClient, state: WebState) -> None:
    state.issues = None
    response = client.get("/api/patterns")
    assert response.status_code == 404
    assert "--data-dir" in response.json()["detail"]


def test_watching_needs_a_screen(client: TestClient, state: WebState) -> None:
    state.screen = None
    assert client.post("/api/watch/start").status_code == 404
    assert client.post("/api/patterns/from-screen", json={"name": "x"}).status_code == 404
    assert client.get("/api/watch").json()["has_screen"] is False


def test_page_has_issues_tab(client: TestClient) -> None:
    page = client.get("/").text
    assert 'id="tab-issues"' in page
    assert 'id="pattern-form"' in page


# --- CLI ---------------------------------------------------------------------------------------


def test_patterns_commands(tmp_path: Path, crash_screen: Image.Image) -> None:
    crash_screen.save(tmp_path / "crash.png")
    data = ["--data-dir", str(tmp_path / "data")]
    assert "No patterns yet" in runner.invoke(app, ["patterns", "list", *data]).output
    added = runner.invoke(
        app,
        [
            "patterns",
            "add",
            str(tmp_path / "crash.png"),
            "-n",
            "Crash",
            "--threshold",
            "0.8",
            *data,
        ],
    )
    assert added.exit_code == 0, added.output
    pattern_id = added.output.split()[1]
    listed = runner.invoke(app, ["patterns", "list", *data]).output
    assert f"{pattern_id}  Crash  1 frames, threshold 0.80" in listed
    missing = runner.invoke(app, ["patterns", "add", str(tmp_path / "x.png"), "-n", "X", *data])
    assert missing.exit_code == cli.EXIT_USAGE
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"x")
    assert runner.invoke(app, ["patterns", "add", str(bad), "-n", "X", *data]).exit_code == 1
    assert runner.invoke(app, ["patterns", "remove", pattern_id, *data]).exit_code == 0
    assert runner.invoke(app, ["patterns", "remove", pattern_id, *data]).exit_code == 1


def test_watch_command(tmp_path: Path, home_screen: Image.Image) -> None:
    data = ["--data-dir", str(tmp_path / "data")]
    no_patterns = runner.invoke(app, ["watch", "-d", "sim", *data])
    assert no_patterns.exit_code == cli.EXIT_USAGE
    home_screen.save(tmp_path / "home.png")
    runner.invoke(app, ["patterns", "add", str(tmp_path / "home.png"), "-n", "Home", *data])
    result = runner.invoke(
        app,
        ["watch", "-d", "sim", "--log", "sim", "--duration", "0.6", "--interval", "0.1", *data],
    )
    assert result.exit_code == 0, result.output
    assert "Watching for: Home" in result.output
    assert "ISSUE #1: Home" in result.output
    assert len(IssueStore(tmp_path / "data" / "issues").all()) == 1


def test_watch_command_reports_a_frozen_screen(tmp_path: Path) -> None:
    data = ["--data-dir", str(tmp_path / "data")]
    result = runner.invoke(
        app,
        ["watch", "-d", "sim", "--frozen-after", "0.005", "--duration", "1", *data],
    )  # 0.3 s: the simulator's home screen does not change
    assert result.exit_code == 0, result.output
    assert "Watching for: a screen frozen for 0.005 min" in result.output
    assert "ISSUE #1: Screen unchanged for" in result.output
    [issue] = IssueStore(tmp_path / "data" / "issues").all()
    assert issue.kind == "frozen"


def test_watch_needs_a_screen(tmp_path: Path, home_screen: Image.Image) -> None:
    data = ["--data-dir", str(tmp_path / "data")]
    home_screen.save(tmp_path / "home.png")
    runner.invoke(app, ["patterns", "add", str(tmp_path / "home.png"), "-n", "Home", *data])
    with SimulatorServer(SimulatedTV()) as server:
        result = runner.invoke(app, ["watch", "-d", f"{server.host}:{server.port}", *data])
    assert result.exit_code == cli.EXIT_USAGE
    assert "watching needs a screen" in result.output


def test_serve_with_watch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tvpilot.web  # noqa: PLC0415

    seen: dict[str, Any] = {}

    def fake_run(state: WebState, **_: Any) -> None:
        seen["watch"] = TestClient(create_app(state)).get("/api/watch").json()

    monkeypatch.setattr(tvpilot.web, "run_server", fake_run)
    args = ["serve", "-d", "sim", "--specs", str(tmp_path), "--no-open", "--watch"]
    result = runner.invoke(app, [*args, "--data-dir", str(tmp_path / "data")])
    assert result.exit_code == 0, result.output
    assert "Not watching: add a pattern" in result.output
    assert seen["watch"]["running"] is False
