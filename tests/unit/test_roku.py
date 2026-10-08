import httpx
import pytest

from tvpilot.devices import App, DeviceError, RokuDevice
from tvpilot.devices.simulator import Screen, SimulatedTV


def _device_with(handler: httpx.MockTransport) -> RokuDevice:
    client = httpx.Client(base_url="http://roku.test:8060", transport=handler)
    return RokuDevice("roku.test", client=client)


def test_info(roku: RokuDevice) -> None:
    info = roku.info()
    assert info.name == "TVPilot Simulator"
    assert info.model == "SIM-1"
    assert info.power_mode == "PowerOn"


def test_apps(roku: RokuDevice) -> None:
    apps = roku.apps()
    assert App("1002", "TubeView", "2.3.1") in apps
    assert len(apps) == 4


def test_launch_and_active_app(roku: RokuDevice) -> None:
    assert roku.active_app() is None
    roku.launch("1003")
    active = roku.active_app()
    assert active is not None
    assert active.name == "MusicBox"


def test_press_changes_simulator_state(roku: RokuDevice, tv: SimulatedTV) -> None:
    roku.press("right")
    assert tv.focus == 1
    roku.press("Select")
    assert tv.screen is Screen.APP


def test_type_text_url_encodes_characters(roku: RokuDevice, tv: SimulatedTV) -> None:
    roku.type_text("a b/?&é")
    assert tv.typed_text == "a b/?&é"


def test_press_rejects_unknown_key_before_sending(roku: RokuDevice) -> None:
    with pytest.raises(ValueError, match="unknown remote key"):
        roku.press("Teleport")


def test_launch_unknown_app_is_device_error(roku: RokuDevice) -> None:
    with pytest.raises(DeviceError, match=r"POST /launch/999: HTTP 404"):
        roku.launch("999")


def test_unreachable_device() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with (
        _device_with(httpx.MockTransport(refuse)) as device,
        pytest.raises(DeviceError, match=r"cannot reach Roku at http://roku\.test:8060"),
    ):
        device.info()


def test_invalid_xml() -> None:
    def garbage(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<apps><app>")

    with (
        _device_with(httpx.MockTransport(garbage)) as device,
        pytest.raises(DeviceError, match="invalid XML"),
    ):
        device.apps()
