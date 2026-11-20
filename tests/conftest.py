from collections.abc import Iterator

import pytest

from tvpilot import cli
from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorServer

_ENV_VARS = (
    "GEMINI_API_KEY",
    "TVPILOT_LLM_API_KEY",
    "TVPILOT_LLM_BASE_URL",
    "TVPILOT_LLM_MODEL",
    "TVPILOT_LLM_TEXT_MODEL",
    "TVPILOT_LLM_VISION_MODEL",
    "TVPILOT_DEVICE",
    "TVPILOT_SCREEN",
    "TVPILOT_SSH_PASSWORD",
)


@pytest.fixture(autouse=True)
def _isolated_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Never read a developer's .env, API keys, or saved model settings during tests."""
    monkeypatch.setattr(cli, "_load_env", lambda: None)
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TVPILOT_CONFIG_DIR", str(tmp_path_factory.mktemp("config")))
    monkeypatch.setenv("TVPILOT_DATA_DIR", str(tmp_path_factory.mktemp("data")))


@pytest.fixture
def tv() -> SimulatedTV:
    return SimulatedTV()


@pytest.fixture
def sim_server(tv: SimulatedTV) -> Iterator[SimulatorServer]:
    with SimulatorServer(tv) as server:
        yield server


@pytest.fixture
def roku(sim_server: SimulatorServer) -> Iterator[RokuDevice]:
    with RokuDevice(sim_server.host, port=sim_server.port) as device:
        yield device
