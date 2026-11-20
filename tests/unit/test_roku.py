import httpx
import pytest

from tvpilot.devices import App, DeviceError, RokuDevice
from tvpilot.devices.base import Playback
from tvpilot.devices.simulator import Screen, SimulatedTV


def _device_with(handler: httpx.MockTransport, *, pauses: list[float] | None = None) -> RokuDevice:
    client = httpx.Client(base_url="http://roku.test:8060", transport=handler)
    waits = pauses if pauses is not None else []
    return RokuDevice("roku.test", client=client, sleep=waits.append)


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

    pauses: list[float] = []
    with (
        _device_with(httpx.MockTransport(refuse), pauses=pauses) as device,
        pytest.raises(DeviceError, match=r"cannot reach Roku at http://roku\.test:8060"),
    ):
        device.info()
    assert pauses == [0.5, 1.0, 2.0, 4.0]


def test_busy_tv_is_tried_again() -> None:
    """A Roku TV reloading its home screen refuses connections for a moment."""
    sent: list[str] = []

    def busy_twice(request: httpx.Request) -> httpx.Response:
        if len(sent) < 2:
            sent.append("refused")
            raise httpx.ConnectTimeout("timed out", request=request)
        sent.append(request.url.path)
        return httpx.Response(200)

    pauses: list[float] = []
    with _device_with(httpx.MockTransport(busy_twice), pauses=pauses) as device:
        device.press("Down")
    assert sent == ["refused", "refused", "/keypress/Down"]
    assert pauses == [0.5, 1.0]


def test_keypress_without_answer_is_not_sent_twice() -> None:
    """The TV may have acted on a keypress whose answer timed out: resending could move twice."""
    sent: list[str] = []

    def slow(request: httpx.Request) -> httpx.Response:
        sent.append(request.method)
        raise httpx.ReadTimeout("timed out", request=request)

    with _device_with(httpx.MockTransport(slow)) as device:
        with pytest.raises(DeviceError):
            device.press("Down")
        assert sent == ["POST"]
        with pytest.raises(DeviceError):
            device.active_app()  # a query is safe to repeat
        assert sent == ["POST"] + ["GET"] * 5


def test_home_screen_channel_is_not_an_app() -> None:
    def home(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'<active-app><app id="562859" type="home" version="14.10.5" '
            b'ui-location="home">Roku Dynamic Menu</app></active-app>',
        )

    with _device_with(httpx.MockTransport(home)) as device:
        assert device.active_app() is None


def test_invalid_xml() -> None:
    def garbage(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<apps><app>")

    with (
        _device_with(httpx.MockTransport(garbage)) as device,
        pytest.raises(DeviceError, match="invalid XML"),
    ):
        device.apps()


def test_playback_on_the_simulator(roku: RokuDevice) -> None:
    assert roku.playback() == Playback("none")
    roku.launch("1001")
    assert roku.playback() == Playback("pause", live=False, app="StreamFlix")
    roku.press("Play")
    assert roku.playback().state == "play"


def test_playback_of_a_live_stream() -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" ?><player state="play" error="false">'
        '<plugin id="41468" name="Tubi - Free Movies &amp; TV" bandwidth="1 bps" />'
        '<is_live blocked="false">true</is_live></player>'
    )

    def media_player(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/query/media-player"
        return httpx.Response(200, text=xml)

    with _device_with(httpx.MockTransport(media_player)) as device:
        assert device.playback() == Playback("play", live=True, app="Tubi - Free Movies & TV")
