import httpx
import pytest

from tvpilot.devices.simulator import SimulatedTV, SimulatorServer


@pytest.fixture
def client(sim_server: SimulatorServer) -> httpx.Client:
    return httpx.Client(base_url=f"http://{sim_server.host}:{sim_server.port}")


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("POST", "/keypress/Teleport", 400),
        ("POST", "/keypress/", 404),
        ("POST", "/keyup/Home", 200),
        ("POST", "/launch/0000", 404),
        ("POST", "/reboot", 404),
        ("GET", "/query/nothing", 404),
    ],
)
def test_status_codes(client: httpx.Client, method: str, path: str, status: int) -> None:
    assert client.request(method, path).status_code == status


def test_keydown_acts_like_keypress(client: httpx.Client, tv: SimulatedTV) -> None:
    client.post("/keydown/Right")
    assert tv.focus == 1


def test_device_info_reports_power(client: httpx.Client, tv: SimulatedTV) -> None:
    tv.press("PowerOff")
    assert "<power-mode>DisplayOff</power-mode>" in client.get("/query/device-info").text


def test_state_endpoint(client: httpx.Client, tv: SimulatedTV) -> None:
    tv.launch("1001")
    state = client.get("/sim/state").json()
    assert state["screen"] == "app"
    assert state["active_app"] == "StreamFlix"


def test_stop_without_start_releases_port() -> None:
    server = SimulatorServer()
    server.stop()
