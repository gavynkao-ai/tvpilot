from collections.abc import Iterator

import pytest

from tvpilot.devices import RokuDevice
from tvpilot.devices.simulator import SimulatedTV, SimulatorServer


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
