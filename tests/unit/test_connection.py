"""Switching the TV and the screen from the web UI, and listing cameras (no hardware needed)."""

import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.devices import DeviceError, RokuDevice, TVDevice
from tvpilot.devices.discovery import DiscoveredDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorServer
from tvpilot.video import FrameError, SimulatorFrameSource
from tvpilot.video.capture import Camera, CaptureCardSource, list_cameras
from tvpilot.web import WebState, create_app
from tvpilot.web.connection import Connection, parse_address
from tvpilot.web.issues import Issues
from tvpilot.web.jobs import Event, Job

GRAY = Image.new("RGB", (64, 36), (90, 90, 90))
BLACK = Image.new("RGB", (64, 36), (0, 0, 0))


class FakeCamera(SimulatorFrameSource):
    """A camera that shows the simulator's picture and remembers being closed."""

    def __init__(self, tv: SimulatedTV, index: int) -> None:
        super().__init__(tv)
        self.index = index
        self.closed = False

    def close(self) -> None:
        self.closed = True


class Harness:
    def __init__(self, tmp_path: Path, tv: SimulatedTV, sim_device: RokuDevice) -> None:
        self.tv = tv
        self.opened: list[FakeCamera] = []
        self.listed: list[dict[str, Any]] = []
        self.state = WebState(
            device=sim_device,
            device_label="sim",
            screen=SimulatorFrameSource(tv),
            specs_dir=tmp_path,
            model_factory=lambda: None,
            describe=tv.describe,
            simulator=tv,
            connection=Connection(
                simulator=tv,
                sim_device=sim_device,
                screen_label="simulator",
                open_camera=self._open_camera,
                find_cameras=self._find_cameras,
                find_devices=lambda timeout: [DiscoveredDevice("192.168.1.20", 8060, "uuid:x")],
                camera_fps=50,
            ),
        )
        self.client = TestClient(create_app(self.state))

    def _open_camera(self, index: int) -> FakeCamera:
        if index == 7:
            raise FrameError("cannot open capture device 7")
        self.opened.append(FakeCamera(self.tv, index))
        return self.opened[-1]

    def _find_cameras(self, *, skip: tuple[int, ...] = ()) -> list[Camera]:
        self.listed.append({"skip": skip})
        cameras = [Camera(0, "MSMF", GRAY), Camera(1, "MSMF", BLACK), Camera(2, "DSHOW", GRAY)]
        return [camera for camera in cameras if camera.index not in skip]

    def events(self) -> list[dict[str, Any]]:
        text = self.client.get("/api/events?since=0&follow=false").text
        return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


@pytest.fixture
def other_tv() -> Iterator[SimulatorServer]:
    """A second simulator, standing in for a real Roku at an address typed in."""
    with SimulatorServer(SimulatedTV()) as server:
        yield server


@pytest.fixture
def web(tmp_path: Path, tv: SimulatedTV, roku: RokuDevice) -> Iterator[Harness]:
    harness = Harness(tmp_path, tv, roku)
    yield harness
    harness.state.connection.close()


def test_describes_the_connection(web: Harness) -> None:
    assert web.client.get("/api/connection").json() == {
        "device": "sim",
        "simulator_available": True,
        "screen": "simulator",
        "camera": None,
        "has_screen": True,
    }


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("192.168.1.20", ("192.168.1.20", 8060)),
        (" roku.local:8061 ", ("roku.local", 8061)),
        ("10.0.0.5:8060", ("10.0.0.5", 8060)),
    ],
)
def test_parse_address(address: str, expected: tuple[str, int]) -> None:
    assert parse_address(address) == expected


@pytest.mark.parametrize(
    "address", ["http://1.2.3.4", "1.2.3.4:0", "1.2.3.4:99999", "a b", "1.2.3.4/x", ":8060"]
)
def test_rejects_anything_but_an_address(web: Harness, address: str) -> None:
    response = web.client.put("/api/connection/device", json={"address": address})
    assert response.status_code == 400
    assert web.state.device_label == "sim"


def test_connects_to_a_roku_and_back_to_the_simulator(
    web: Harness, other_tv: SimulatorServer
) -> None:
    address = f"{other_tv.host}:{other_tv.port}"
    info = web.client.put("/api/connection/device", json={"address": address}).json()
    assert info["device"] == address
    # The simulator's picture is not this TV's, so the screen goes until a camera is chosen.
    assert info["screen"] == "none"
    assert info["has_screen"] is False
    assert web.state.simulator is None
    assert web.state.describe is None
    assert web.client.post("/api/press", json={"keys": ["Right"]}).status_code == 200
    assert other_tv.tv.focus == 1  # the key went to the new TV
    assert web.tv.focus == 0

    info = web.client.put("/api/connection/device", json={"address": "SIM"}).json()
    assert info["device"] == "sim"
    assert info["screen"] == "simulator"
    assert web.state.simulator is web.tv
    assert web.client.get("/api/screen.jpg").status_code == 200
    assert [e["connection"]["device"] for e in web.events() if e["type"] == "connection"] == [
        address,
        "sim",
    ]


def test_unreachable_tv_keeps_the_current_one(web: Harness) -> None:
    def refuse(host: str, port: int) -> TVDevice:
        raise DeviceError(f"cannot reach Roku at http://{host}:{port}")

    web.state.connection.open_device = refuse
    response = web.client.put("/api/connection/device", json={"address": "192.168.1.99"})
    assert response.status_code == 502
    assert "control by mobile apps" in response.json()["detail"]
    assert web.state.device_label == "sim"


def test_simulator_only_with_device_sim(web: Harness) -> None:
    web.state.connection.simulator = None
    response = web.client.put("/api/connection/device", json={"address": "sim"})
    assert response.status_code == 400


def test_finds_rokus(web: Harness) -> None:
    found = web.client.get("/api/connection/discover").json()
    assert found == [{"host": "192.168.1.20", "port": 8060}]


def test_lists_cameras_with_previews(web: Harness) -> None:
    cameras = web.client.get("/api/connection/cameras").json()
    assert [(c["index"], c["blank"], c["in_use"]) for c in cameras] == [
        (0, False, False),
        (1, True, False),
        (2, False, False),
    ]
    assert cameras[0]["preview"].startswith("data:image/jpeg;base64,")
    assert (cameras[0]["width"], cameras[0]["height"]) == (64, 36)


def test_switches_cameras_and_closes_the_old_one(web: Harness) -> None:
    info = web.client.put("/api/connection/screen", json={"kind": "camera", "index": 2}).json()
    assert info == {
        "device": "sim",
        "simulator_available": True,
        "screen": "camera 2",
        "camera": 2,
        "has_screen": True,
    }
    assert web.client.get("/api/screen.jpg").status_code == 200

    # The camera in use is listed from its live picture, not opened a second time.
    cameras = web.client.get("/api/connection/cameras").json()
    assert web.listed[-1] == {"skip": (2,)}
    assert [(c["index"], c["in_use"]) for c in cameras] == [(0, False), (1, False), (2, True)]

    web.client.put("/api/connection/screen", json={"kind": "camera", "index": 0})
    first, second = web.opened
    assert first.closed
    assert not second.closed
    web.client.put("/api/connection/screen", json={"kind": "none"})
    assert second.closed
    assert web.client.get("/api/screen.jpg").status_code == 404


def test_camera_that_does_not_open(web: Harness) -> None:
    response = web.client.put("/api/connection/screen", json={"kind": "camera", "index": 7})
    assert response.status_code == 503
    assert "cannot open" in response.json()["detail"]
    assert web.state.screen is None
    assert web.events()[-1]["connection"]["screen"] == "none"


def test_screen_requests_are_checked(web: Harness) -> None:
    put = web.client.put
    assert put("/api/connection/screen", json={"kind": "camera"}).status_code == 400
    assert put("/api/connection/screen", json={"kind": "camera", "index": -1}).status_code == 422
    assert put("/api/connection/screen", json={"kind": "file"}).status_code == 422
    web.state.simulator = None
    assert put("/api/connection/screen", json={"kind": "simulator"}).status_code == 400


def test_no_switching_while_a_job_runs(web: Harness) -> None:
    release = threading.Event()

    def body(job: Job, publish: Callable[[Event], None]) -> dict[str, Any]:
        release.wait(5)
        return {"status": "done"}

    web.state.jobs.start("run", "busy", body)
    try:
        for path, request in [
            ("/api/connection/device", {"address": "sim"}),
            ("/api/connection/screen", {"kind": "none"}),
        ]:
            response = web.client.put(path, json=request)
            assert response.status_code == 409
            assert "job is running" in response.json()["detail"]
    finally:
        release.set()
        web.state.jobs.wait()
    assert web.state.connection.screen_label == "simulator"


def test_no_switching_while_recording_or_watching(web: Harness, tmp_path: Path) -> None:
    web.client.post("/api/record/start")
    response = web.client.put("/api/connection/screen", json={"kind": "none"})
    assert response.status_code == 409
    assert "recording" in response.json()["detail"]
    web.client.post("/api/record/stop", json={"ai": False})
    web.state.jobs.wait()

    web.state.issues = Issues(tmp_path / "data")
    web.state.issues.patterns.add_images("Black", [BLACK])
    assert web.client.post("/api/watch/start").status_code == 200
    try:
        response = web.client.put("/api/connection/screen", json={"kind": "none"})
        assert response.status_code == 409
        assert "watching" in response.json()["detail"]
    finally:
        web.state.issues.close()
    # A stopped watcher keeps the old screen, so switching drops it for a new one.
    assert web.client.put("/api/connection/screen", json={"kind": "none"}).status_code == 200
    assert web.state.issues.watcher is None


# --- list_cameras and the CLI ---------------------------------------------------------------


class FakeSource:
    def __init__(self, index: int) -> None:
        if index in (1, 3):
            raise FrameError(f"cannot open capture device {index}")
        self.index = index
        self.backend = "MSMF"
        self.closed = False

    def capture(self) -> Image.Image:
        return GRAY

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "FakeSource":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def test_list_cameras_skips_what_does_not_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tvpilot.video.capture.import_cv2", lambda purpose: object())
    opened: list[int] = []

    def open_source(index: int) -> CaptureCardSource:
        opened.append(index)
        return FakeSource(index)  # type: ignore[return-value]

    found = list_cameras(5, skip=[2], open_source=open_source)
    assert [(camera.index, camera.backend) for camera in found] == [(0, "MSMF"), (4, "MSMF")]
    assert opened == [0, 1, 3, 4]


def test_list_cameras_without_opencv(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(purpose: str) -> object:
        raise ImportError("capture cards need OpenCV")

    monkeypatch.setattr("tvpilot.video.capture.import_cv2", missing)
    with pytest.raises(FrameError, match="OpenCV"):
        list_cameras()


def test_cameras_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    found = [Camera(0, "MSMF", GRAY), Camera(1, "DSHOW", BLACK)]
    monkeypatch.setattr(cli, "list_cameras", lambda: found)
    result = CliRunner().invoke(cli.app, ["cameras", "--save", str(tmp_path / "shots")])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0].startswith("0  MSMF    64x36")
    assert "black" not in lines[0]
    assert lines[1].startswith("1  DSHOW   64x36  (black: no signal?)")
    assert (tmp_path / "shots" / "camera-1.jpg").is_file()


def test_cameras_command_finds_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "list_cameras", lambda: [])
    result = CliRunner().invoke(cli.app, ["cameras"])
    assert result.exit_code == 1
    assert "no camera opens" in result.output
