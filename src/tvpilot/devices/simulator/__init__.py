"""A hardware-free TV for demos and end-to-end tests."""

from tvpilot.devices.simulator.server import SimulatorServer
from tvpilot.devices.simulator.tv import Screen, SimulatedTV

__all__ = ["Screen", "SimulatedTV", "SimulatorServer"]
