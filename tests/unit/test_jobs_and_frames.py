import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from tvpilot.video import FrameError
from tvpilot.video.shared import LatestFrame
from tvpilot.web import jobs as jobs_module
from tvpilot.web.jobs import JobBusyError, JobManager

# --- JobManager -------------------------------------------------------------------------------


def test_job_lifecycle_and_events() -> None:
    manager = JobManager()
    assert manager.replay_cursor() == 0

    def body(job: Any, publish: Any) -> dict[str, Any]:
        publish({"type": "log", "message": "working"})
        return {"status": "passed", "summary": "ok"}

    job = manager.start("run", "Test", body)
    manager.wait()
    events = manager.events_since(0)
    assert [e["type"] for e in events] == ["job_started", "log", "job_finished"]
    assert [e["id"] for e in events] == [0, 1, 2]
    assert events[-1]["job"]["status"] == "passed"
    assert job.status == "passed"
    assert manager.replay_cursor() == 0
    assert manager.events_since(3) == []
    assert not manager.stop()


def test_only_one_job_at_a_time() -> None:
    manager = JobManager()
    gate = threading.Event()

    def held(job: Any, publish: Any) -> dict[str, Any]:
        gate.wait(5)
        return {"status": "passed"}

    manager.start("run", "A", held)
    with pytest.raises(JobBusyError):
        manager.start("run", "B", lambda job, publish: {"status": "passed"})
    assert manager.stop()
    assert manager.current is not None
    assert manager.current.stop_requested.is_set()
    gate.set()
    manager.wait()


def test_crashing_job_is_reported(capsys: pytest.CaptureFixture[str]) -> None:
    manager = JobManager()

    def boom(job: Any, publish: Any) -> dict[str, Any]:
        raise RuntimeError("bad things")

    manager.start("run", "Crash", boom)
    manager.wait()
    final = manager.events_since(0)[-1]
    assert final["status"] == "error"
    assert final["message"] == "RuntimeError: bad things"
    assert "Traceback" in capsys.readouterr().err


def test_old_events_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs_module, "MAX_EVENTS", 3)
    manager = JobManager()
    for n in range(5):
        manager.publish({"type": "log", "message": str(n)})
    assert [e["message"] for e in manager.events_since(0)] == ["2", "3", "4"]
    assert manager.next_event_id == 5


def test_waiting_for_events() -> None:
    manager = JobManager()
    threading.Timer(0.05, manager.publish, [{"type": "log"}]).start()
    started = time.monotonic()
    assert len(manager.events_since(0, timeout=2)) == 1
    assert time.monotonic() - started < 1


# --- LatestFrame ------------------------------------------------------------------------------


class Counter:
    """A source whose frames get brighter with every capture."""

    def __init__(self) -> None:
        self.count = 0
        self.fail = False

    def capture(self) -> Image.Image:
        if self.fail:
            raise FrameError("no signal")
        self.count += 1
        return Image.new("L", (4, 4), min(255, self.count))


def test_capture_returns_a_frame_taken_after_the_call() -> None:
    source = Counter()
    with LatestFrame(source, fps=50) as shared:
        time.sleep(0.1)
        before = source.count
        level = shared.capture().getpixel((0, 0))
        assert isinstance(level, int)
        assert level > before  # newer than anything captured before the call
        latest = shared.latest().getpixel((0, 0))
        assert isinstance(latest, int)
        assert latest >= level


def test_without_thread_reads_directly() -> None:
    source = Counter()
    shared = LatestFrame(source)
    assert shared.capture().getpixel((0, 0)) == 1
    assert shared.latest().getpixel((0, 0)) == 1  # cached
    assert source.count == 1


def test_errors_surface_only_without_a_good_frame() -> None:
    source = Counter()
    source.fail = True
    shared = LatestFrame(source)
    with pytest.raises(FrameError):
        shared.capture()
    source.fail = False
    shared.capture()
    with LatestFrame(source, fps=50) as running:
        running.capture()
        source.fail = True
        time.sleep(0.05)
        assert running.capture() is not None  # keeps serving the last good frame


def test_newer_hands_each_frame_once() -> None:
    source = Counter()
    assert LatestFrame(source).newer(-1)[0] == 1  # without a thread: a fresh read
    with LatestFrame(source, fps=100) as shared:
        first, _ = shared.newer(-1)
        second, image = shared.newer(first)
        assert second > first
        level = image.getpixel((0, 0))
        assert isinstance(level, int)
        assert level >= second
        assert shared.frame_number >= second


def test_frame_loop_keeps_its_rate_when_reads_are_slow(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]  # a fake clock, so the test does not depend on how busy the machine is

    class Slow(Counter):
        def capture(self) -> Image.Image:
            now[0] += 0.02  # like a capture card waiting 20 ms for the next frame
            return super().capture()

    monkeypatch.setattr("tvpilot.video.shared.time", SimpleNamespace(monotonic=lambda: now[0]))
    shared = LatestFrame(Slow(), fps=25)  # 40 ms per frame
    waits: list[float] = []

    def wait(timeout: float | None = None) -> bool:
        waits.append(timeout or 0.0)
        if len(waits) >= 3:
            shared._stop.set()
        return shared._stop.is_set()

    shared._stop.wait = wait  # type: ignore[method-assign]
    shared._run()
    assert waits == pytest.approx([0.02] * 3)  # only the rest of each period, not a full one


def test_reader_reports_its_frame_rate() -> None:
    shared = LatestFrame(Counter(), fps=50)
    assert shared.rate == 0.0
    shared._times.extend([10.0, 10.1, 10.2, 10.3, 10.4])  # five frames 100 ms apart
    assert shared.rate == pytest.approx(10.0)
    # The reader thread records the times. How fast it runs depends on the machine (a CI Mac
    # managed 7.5 of 50 fps), so only check that it reports something.
    with LatestFrame(Counter(), fps=50) as live:
        deadline = time.monotonic() + 5
        while live.rate == 0.0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert live.rate > 0
