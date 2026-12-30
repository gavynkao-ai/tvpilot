"""A camera's picture settings: reading, checking, remembering, and changing them in both front
ends (no hardware: a camera that answers the V4L2 calls)."""

import json
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tvpilot import cli
from tvpilot.devices import RokuDevice
from tvpilot.video import controls as module
from tvpilot.video.controls import CONTROLS, CameraControls, CameraSettings, ControlError
from tvpilot.web import WebState, create_app
from tvpilot.web.connection import Connection

MANUAL, AUTO = 1, 3


class Camera:
    """What the camera holds; stays when its controls are closed, until it is unplugged."""

    # name: (type, minimum, maximum, step, default)
    SPECS: ClassVar = {
        "auto_exposure": (module.MENU, 0, 3, 1, AUTO),
        "exposure_time_absolute": (module.INTEGER, 1, 10000, 1, 156),
        "sharpness": (module.INTEGER, 0, 200, 10, 100),
        "white_balance_automatic": (module.BOOLEAN, 0, 1, 1, 1),
    }
    MENU: ClassVar = {MANUAL: b"Manual Mode", AUTO: b"Aperture Priority Mode"}

    def __init__(self) -> None:
        self.unplug()

    def unplug(self) -> None:
        self.values = {name: spec[4] for name, spec in self.SPECS.items()}

    def controls(self, index: int) -> "FakeControls":
        if index != 0:
            raise ControlError(f"cannot open camera {index}: No such file or directory")
        return FakeControls(self)


class FakeControls(CameraControls):
    camera = "Test Camera 32e4 5234"

    def __init__(self, camera: Camera) -> None:
        self.index, self._fd, self.device = 0, -1, camera

    def _ioctl(self, request: int, data: bytes) -> bytes:
        number = int.from_bytes(data[:4], "little")
        name = next(n for n, i in CONTROLS.items() if i == number)
        if name not in Camera.SPECS:
            raise OSError(22, "Invalid argument")
        kind, low, high, step, default = Camera.SPECS[name]
        if request == module.QUERYCTRL:
            automatic = self.device.values["auto_exposure"] == AUTO
            locked = name == "exposure_time_absolute" and automatic
            flags = module.FLAG_INACTIVE if locked else 0
            return module.QUERY.pack(number, kind, b"x", low, high, step, default, flags)
        if request == module.QUERYMENU:
            index = int.from_bytes(data[4:8], "little")
            if index not in Camera.MENU:
                raise OSError(22, "Invalid argument")
            return module.MENU_ITEM.pack(number, index, Camera.MENU[index], 0)
        if request == module.S_CTRL:
            self.device.values[name] = module.VALUE.unpack(data)[1]
        return module.VALUE.pack(number, self.device.values[name])


@pytest.fixture
def camera() -> Camera:
    return Camera()


@pytest.fixture
def settings(camera: Camera, tmp_path: Path) -> CameraSettings:
    return CameraSettings(tmp_path / "data" / "camera.json", camera.controls)


def test_lists_only_what_the_camera_has(camera: Camera) -> None:
    with camera.controls(0) as controls:
        found = {control.name: control for control in controls.all()}
    assert list(found) == [name for name in CONTROLS if name in Camera.SPECS]
    assert found["auto_exposure"].options == {1: "Manual Mode", 3: "Aperture Priority Mode"}
    assert not found["exposure_time_absolute"].active  # automatic exposure is in charge
    assert found["sharpness"].active


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("auto_exposure", 2, "must be one of"),
        ("sharpness", 201, "from 0 to 200"),
        ("sharpness", 55, "steps of 10"),
        ("exposure_time_absolute", 100, "switch it to manual"),
        ("gain", 1, "no control"),
        ("rm -rf", 1, "no control"),
    ],
)
def test_refuses_bad_values(camera: Camera, name: str, value: int, message: str) -> None:
    before = dict(camera.values)
    with camera.controls(0) as controls, pytest.raises(ControlError, match=message):
        controls.set(name, value)
    assert camera.values == before


def test_settings_come_back_after_the_camera_lost_them(
    camera: Camera, settings: CameraSettings
) -> None:
    # The switch is set first, whatever the order given: the time is locked until then.
    settings.set(0, {"exposure_time_absolute": 80, "auto_exposure": MANUAL})
    settings.set(0, {"sharpness": 150})
    chosen = dict(camera.values)
    camera.unplug()
    settings.restore(0)
    assert camera.values == chosen
    settings.restore(5)  # no such camera: nothing happens


def test_a_refused_value_is_not_remembered(settings: CameraSettings) -> None:
    with pytest.raises(ControlError):
        settings.set(0, {"auto_exposure": MANUAL, "sharpness": 999})
    assert settings.saved("Test Camera 32e4 5234") == {"auto_exposure": MANUAL}


def test_reset(camera: Camera, settings: CameraSettings) -> None:
    defaults = dict(camera.values)
    settings.set(0, {"auto_exposure": MANUAL, "exposure_time_absolute": 80, "sharpness": 150})
    settings.reset(0)
    assert camera.values == defaults
    assert json.loads(settings.path.read_text()) == {}


@pytest.mark.parametrize("content", ["", "[]", '{"Test Camera 32e4 5234": {"sharpness": "x"}}'])
def test_a_damaged_file_is_ignored(settings: CameraSettings, content: str) -> None:
    settings.path.parent.mkdir()
    settings.path.write_text(content)
    assert settings.saved("Test Camera 32e4 5234") == {}


def web(tmp_path: Path, roku: RokuDevice, settings: CameraSettings, screen: str) -> TestClient:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        connection=Connection(screen_label=screen, camera_settings=settings),
    )
    return TestClient(create_app(state))


def test_web(tmp_path: Path, roku: RokuDevice, camera: Camera, settings: CameraSettings) -> None:
    client = web(tmp_path, roku, settings, "camera 0")
    url = "/api/camera/controls"
    assert client.get(url).json()["controls"][0]["name"] == "auto_exposure"
    changed: dict[str, Any] = client.put(url, json={"name": "auto_exposure", "value": 1}).json()
    assert changed["controls"][1]["active"]  # the exposure time can be set now
    assert camera.values["auto_exposure"] == MANUAL
    refused = client.put(url, json={"name": "sharpness", "value": 999})
    assert refused.status_code == 400
    assert "from 0 to 200" in refused.json()["detail"]
    client.post(f"{url}/reset")
    assert camera.values["auto_exposure"] == AUTO


def test_web_without_a_camera(tmp_path: Path, roku: RokuDevice, settings: CameraSettings) -> None:
    for screen, status in (("simulator", 409), ("camera 3", 503)):
        client = web(tmp_path, roku, settings, screen)
        assert client.get("/api/camera/controls").status_code == status


def test_cli(monkeypatch: pytest.MonkeyPatch, camera: Camera, settings: CameraSettings) -> None:
    monkeypatch.setattr(cli, "_camera_settings", lambda data_dir=None: settings)
    run = CliRunner().invoke
    shown = run(cli.app, ["camera", "show"])
    assert "1=Manual Mode, 3=Aperture Priority Mode; default 3" in shown.output
    assert run(cli.app, ["camera", "set", "auto_exposure=1", "sharpness=150"]).exit_code == 0
    assert camera.values["sharpness"] == 150
    assert run(cli.app, ["camera", "set", "sharpness=high"]).exit_code == 2
    assert run(cli.app, ["camera", "set", "sharpness=999"]).exit_code == 1
    assert run(cli.app, ["camera", "show", "4"]).exit_code == 1
    assert run(cli.app, ["camera", "reset"]).exit_code == 0
    assert camera.values["sharpness"] == 100
